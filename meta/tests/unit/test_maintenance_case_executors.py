# -*- coding: utf-8 -*-
"""[P0-6b 2026-11-23] 维保 case 领域动作执行器单测。

覆盖:
  · L12：MAINT_NOTIFICATION / MAINT_FAILURE 的 allowed_action_codes 均已注册；
  · create_work_order：建维保工单（order_type=maintenance + equipment_id）；
  · 幂等：同一 case 重复执行返回原工单（验收 T5）；
  · 来源校验：非 equipment / 设备不存在需拒绝。
"""
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

import pytest

pytestmark = pytest.mark.unit

from meta.core.case_kernel.executors import (  # noqa: E402
    CaseActionContext,
    CaseExecutionError,
    get_case_executor,
    registered_action_codes,
)
from meta.services import equipment_case_executor as maintenance  # noqa: E402

CASE_TYPE_NOTIFICATION = maintenance.CASE_TYPE_NOTIFICATION
CASE_TYPE_FAILURE = maintenance.CASE_TYPE_FAILURE


class _MemDS:
    """最小内存 DataSource：只实现执行器用到的 query / insert。"""

    def __init__(self, equipment):
        self.equipment = {int(row['id']): dict(row) for row in equipment}
        self.work_orders = {}
        self._seq = 0

    def query(self, sql, params=None):
        params = list(params or [])
        if 'FROM equipment' in sql:
            row = self.equipment.get(int(params[0]))
            return [dict(row)] if row else []
        if 'FROM work_orders' in sql:
            case_id = params[1]
            return [dict(row) for row in self.work_orders.values()
                    if row.get('source_case_id') == case_id][:1]
        raise AssertionError('未预期 SQL: %s' % sql)

    def insert(self, table, values):
        assert table == 'work_orders'
        self._seq += 1
        row = dict(values)
        row['id'] = self._seq
        self.work_orders[row['id']] = row
        return row['id']

    def execute(self, sql, params=None):  # 执行器不应写其它表
        raise AssertionError('未预期写库: %s' % sql)


def _ctx(case, action, ds, line=None):
    return CaseActionContext(
        data_source=ds, case=case, action=action, line=line,
        case_type=CASE_TYPE_FAILURE, actor='tester')


def _case(source_type='equipment', source_id=101, severity='high'):
    return {
        'id': 7,
        'tenant_id': 1,
        'source_object_type': source_type,
        'source_object_id': source_id,
        'severity': severity,
    }


def _equipment(id_=101):
    return [{'id': id_, 'tenant_id': 1, 'equipment_no': 'EQ-000101',
             'name': '空压机', 'lifecycle_status': 'IN_STOCK'}]


# ─────────────────────────────────────────────────────────────────────────────
# 注册
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('case_type', [CASE_TYPE_NOTIFICATION, CASE_TYPE_FAILURE])
def test_actions_registered_per_case_type(case_type):
    codes = set(registered_action_codes(case_type))
    assert {'create_work_order', 'record_downtime', 'scrap'} <= codes
    for code in ('create_work_order', 'record_downtime', 'scrap'):
        assert get_case_executor(case_type, code) is not None


# ─────────────────────────────────────────────────────────────────────────────
# create_work_order
# ─────────────────────────────────────────────────────────────────────────────

def test_create_work_order_builds_maintenance_order():
    ds = _MemDS(_equipment())
    executor = get_case_executor(CASE_TYPE_FAILURE, 'create_work_order')
    ctx = _ctx(_case(), {'id': 11, 'action_code': 'create_work_order'}, ds)

    executor.validate(ctx)
    result = executor.execute(ctx)

    assert result.result['work_order_id'] == 1
    assert result.result['equipment_id'] == 101
    order = ds.work_orders[1]
    assert order['order_type'] == 'maintenance'
    assert order['status'] == 'New'
    assert order['equipment_id'] == 101
    assert order['source_case_id'] == 7
    assert order['severity'] == 'high'
    assert order['work_order_no'].startswith('WO-')


def test_create_work_order_is_idempotent_per_case():
    ds = _MemDS(_equipment())
    executor = get_case_executor(CASE_TYPE_NOTIFICATION, 'create_work_order')
    ctx = _ctx(_case(), {'id': 11, 'action_code': 'create_work_order'}, ds)

    first = executor.execute(ctx)
    second = executor.execute(ctx)

    assert second.result['work_order_id'] == first.result['work_order_id']
    assert second.result['idempotent'] is True
    assert len(ds.work_orders) == 1


def test_create_work_order_rejects_non_equipment_source():
    ds = _MemDS(_equipment())
    executor = get_case_executor(CASE_TYPE_FAILURE, 'create_work_order')
    ctx = _ctx(_case(source_type='location'), {'id': 11}, ds)

    with pytest.raises(CaseExecutionError) as exc:
        executor.validate(ctx)
    assert 'CASE_SOURCE_INVALID' in str(exc.value)


def test_create_work_order_rejects_missing_equipment():
    ds = _MemDS(_equipment())
    executor = get_case_executor(CASE_TYPE_FAILURE, 'create_work_order')
    ctx = _ctx(_case(source_id=999), {'id': 11}, ds)

    with pytest.raises(CaseExecutionError) as exc:
        executor.validate(ctx)
    assert 'CASE_SOURCE_INVALID' in str(exc.value)


# ─────────────────────────────────────────────────────────────────────────────
# 追溯型动作
# ─────────────────────────────────────────────────────────────────────────────

def test_record_downtime_writes_ledger(monkeypatch):
    ds = _MemDS(_equipment())
    calls = {}
    closed = {'id': 5, 'downtime_no': 'ED-20261130-0001',
              'end_at': '2026-11-30 09:45:00'}

    class _FakeService:
        def __init__(self, data_source=None):
            calls['ds'] = data_source

        def open(self, equipment_id, **kwargs):
            calls['open'] = (equipment_id, kwargs)
            return {'downtime': dict(closed, end_at=None)}

        def close(self, downtime_id, **kwargs):
            calls['close'] = (downtime_id, kwargs)

        def find_open(self, equipment_id):
            return dict(closed)

    monkeypatch.setattr(
        'meta.services.equipment_downtime_service.EquipmentDowntimeService',
        _FakeService)

    executor = get_case_executor(CASE_TYPE_FAILURE, 'record_downtime')
    ctx = _ctx(_case(), {'id': 12, 'action_code': 'record_downtime', 'qty': 45}, ds)

    executor.validate(ctx)
    result = executor.execute(ctx)

    assert calls['ds'] is ds
    equipment_id, opened = calls['open']
    assert equipment_id == 101
    assert opened['source'] == 'WORK_ORDER'
    assert opened['downtime_type'] == 'unplanned'
    assert opened['reason_code'] == 'EQUIP_FAILURE'
    assert 'close' in calls
    assert result.result['recorded'] is True
    assert result.result['downtime_minutes'] == 45
    assert result.result['downtime_no'] == 'ED-20261130-0001'
    assert result.result['status'] == 'closed'
    assert ds.work_orders == {}


def test_scrap_records_trace_only():
    ds = _MemDS(_equipment())
    executor = get_case_executor(CASE_TYPE_FAILURE, 'scrap')
    ctx = _ctx(_case(), {'id': 13, 'action_code': 'scrap'}, ds)

    executor.validate(ctx)
    result = executor.execute(ctx)

    assert result.result['external_code'] == 'SCRAP'
    assert result.result['equipment_id'] == 101
