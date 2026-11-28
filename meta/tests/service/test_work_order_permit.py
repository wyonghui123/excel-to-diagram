# -*- coding: utf-8 -*-
"""工作许可门禁（批次 4 / v391）。

覆盖:
  ① 无许可 → 阻断（reason=missing）
  ② 许可未签发 → 阻断（reason=not_issued）
  ③ 许可已过期 → 阻断（reason=expired）
  ④ 有效期内已签发 → 放行
  ⑤ 旁路需 allow_permit_bypass + release_override_reason 同时满足

口径: `work_order_permits` 表结构取自 generated_schema.sql（create_tables），
      不手搓 DDL；许可类型码值来自 PERMIT_TYPE 字典，测试直接写码值。
"""

from __future__ import annotations

import pytest

from meta.core.asset_rule_codes import (
    RULES,
    WO_PERMIT_NOT_FOUND,
    WO_PERMIT_STATUS_INVALID,
    WO_PERMIT_TYPE_REQUIRED,
    WO_RELEASE_PERMIT_REQUIRED,
)
from meta.core.asset_rule_params import PARAM_ALLOW_PERMIT_BYPASS
from meta.core.sql_adapters import SQLiteAdapter
from meta.services.work_order_service import (
    PERMIT_BYPASS_EVENT,
    STATUS_IN_PROGRESS,
    WorkOrderError,
    WorkOrderService,
)
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = (
    'work_orders',
    'work_order_operations',
    'work_order_permits',
    'service_events',
    'change_events',
    'number_sequences',
    'rule_traces',
    # work_orders / change_events 的外键父表：连接池强制 PRAGMA foreign_keys=ON，
    # 父表缺失时 INSERT 会报 "no such table"（与业务无关，只为满足引用完整性）
    'type_definitions',
    'sales_order_schedules',
    'sales_orders',
    'sales_order_lines',
    'customer_accounts',
    'sla_coverages',
    'equipment',
    'skills',
    'resource_groups',
    'cases',
    'work_plans',
    'work_plan_lines',
    'work_plan_forecasts',
    'audit_logs',
    # work_order_operations.planned_subcontractor_party_id 外键父表（并发工序外协）
    'parties',
)
NOW = '2026-06-01 10:00:00'


@pytest.fixture()
def ds(tmp_path):
    adapter = SQLiteAdapter()
    adapter.connect(path=str(tmp_path / 'work_order_permit.db'))
    create_tables(adapter, TABLES, with_indexes=True)
    return adapter


def _work_order(ds, required=1):
    cursor = insert(ds, 'work_orders', work_order_no='WO-PT-1',
                    order_type='service', status='New',
                    is_permit_required=required)
    wo_id = cursor.lastrowid
    insert(ds, 'work_order_operations', work_order_id=wo_id, seq=1,
           operation_name='拆检', count_point=0, status='completed')
    return wo_id


def _release(svc, wo_id, **kwargs):
    return svc.start_work_order(wo_id, now=NOW, actor='tester', **kwargs)


def _events(ds, wo_id):
    return [row['event_type'] for row in ds.query(
        'SELECT event_type FROM service_events WHERE work_order_id = ?',
        [wo_id])]


def test_release_blocked_without_permit(ds):
    """无任何许可：阻断并给出 reason=missing。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.rule == WO_RELEASE_PERMIT_REQUIRED
    assert exc.value.details['reason'] == 'missing'
    assert ds.query('SELECT status FROM work_orders WHERE id = ?',
                    [wo_id])[0]['status'] == 'New'


def test_release_blocked_when_permit_not_issued(ds):
    """许可申请中（未签发）：阻断并给出 reason=not_issued。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {'permit_type': 'electrical',
                              'status': 'requested', 'permit_no': 'PT-T-001'})

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.rule == WO_RELEASE_PERMIT_REQUIRED
    assert exc.value.details['reason'] == 'not_issued'


def test_release_blocked_when_permit_expired(ds):
    """已签发但有效期已过：阻断并给出 reason=expired。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {
        'permit_type': 'thermal', 'permit_no': 'PT-T-002',
        'valid_from': '2026-01-01 00:00:00',
        'valid_to': '2026-05-31 23:59:59',
    })

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.details['reason'] == 'expired'


def test_release_passes_with_valid_permit(ds):
    """有效期内已签发：放行并写 released_at。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {
        'permit_type': 'confined_space', 'permit_no': 'PT-T-003',
        'valid_from': '2026-05-01 00:00:00',
        'valid_to': '2026-06-30 23:59:59',
    })

    out = _release(svc, wo_id)

    assert out['status'] == STATUS_IN_PROGRESS
    assert ds.query('SELECT released_at FROM work_orders WHERE id = ?',
                    [wo_id])[0]['released_at'] == NOW


def test_permit_guards_emit_block_traces(ds):
    """3 条许可入参/查无阻断：各落 1 行 block trace，rule_key 来自 RULES。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)

    with pytest.raises(WorkOrderError):
        svc.record_permit(wo_id, {'permit_type': ''})
    with pytest.raises(WorkOrderError):
        svc.record_permit(wo_id, {'permit_type': 'electrical',
                                  'status': 'bogus'})
    with pytest.raises(WorkOrderError):
        svc.revoke_permit(999999)

    rows = ds.query(
        "SELECT violation_code, rule_key, decision, object_type "
        "FROM rule_traces WHERE decision = 'block' ORDER BY id")
    assert [row['violation_code'] for row in rows] == [
        WO_PERMIT_TYPE_REQUIRED, WO_PERMIT_STATUS_INVALID, WO_PERMIT_NOT_FOUND]
    for row in rows:
        assert row['rule_key'] == RULES[row['violation_code']]['rule_key']
        assert row['object_type'] == 'work_order_permit'


def test_permit_bypass_requires_reason(ds, monkeypatch):
    """旁路：参数开启但无原因仍阻断；原因齐备才放行并留痕。"""
    wo_id = _work_order(ds)
    svc = WorkOrderService(ds)
    monkeypatch.setattr(
        svc, '_rule_parameter_with_dims',
        lambda code, default, dims: True
        if code == PARAM_ALLOW_PERMIT_BYPASS else default)

    with pytest.raises(WorkOrderError):
        _release(svc, wo_id)

    out = _release(svc, wo_id, release_override_reason='抢修放行')

    assert out['status'] == STATUS_IN_PROGRESS
    assert PERMIT_BYPASS_EVENT in _events(ds, wo_id)
    row = ds.query('SELECT release_override_reason FROM work_orders WHERE id = ?',
                   [wo_id])[0]
    assert row['release_override_reason'] == '抢修放行'
