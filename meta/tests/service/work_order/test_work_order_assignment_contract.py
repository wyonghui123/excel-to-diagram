# -*- coding: utf-8 -*-
"""工单项目 / 项目任务归属：单一判定实现的两入口契约（O3-6）。

依据:
  docs/specs/plan-asset-rule-model-hardening-2026-11-28.md §13.8.8-§13.8.11

口径:
  · 规则实现唯一真源 = meta/services/project_task_guard.check_assignment；
    声明式入口（guard_registry）与服务入口（WorkOrderService）只做取数 / 结果映射。
  · 规则码、状态集合、表名不在 YAML params 重复声明（SSOT）。
"""
import os
from pathlib import Path
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.guard_registry import (
    GuardContext, work_order_project_task_same_project as guard,
)
from meta.services import project_task_guard as ptg
from meta.services.work_order_service import WorkOrderError, WorkOrderService

_PARAMS = {
    'project_field': 'project_id',
    'task_field': 'project_task_id',
    'source_type_field': 'source_demand_type',
    'source_type_value': 'project_task',
    'source_id_field': 'source_demand_id',
}

_SCHEMA = """
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    design_mode TEXT
);
CREATE TABLE project_tasks (
    id INTEGER PRIMARY KEY,
    project_id INTEGER,
    task_type TEXT,
    status TEXT
);
"""


class _DS:
    """最小 data_source：只实现 guard / service 需要的 query。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _ds():
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    return _DS(conn)


def _add_project(ds, pid, mode):
    ds.conn.execute('INSERT INTO projects (id, design_mode) VALUES (?, ?)',
                    [pid, mode])


def _add_task(ds, tid, pid, task_type='activity', status='planned'):
    ds.conn.execute(
        'INSERT INTO project_tasks (id, project_id, task_type, status) '
        'VALUES (?, ?, ?, ?)', [tid, pid, task_type, status])


def _declarative(ds, payload, old=None):
    ctx = GuardContext(object_id='work_order', action='crud_create',
                       params=payload, old_data=old or {}, data_source=ds,
                       declaration={'params': dict(_PARAMS)})
    return guard(ctx)


def _service_call(ds, payload, old=None):
    return WorkOrderService(ds).validate_project_scope(payload, existing=old)


# ------------------------------------------------------------------ G1 / G2


def test_g1_task_requires_project():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_task(ds, 11, 1)
    payload = {'project_task_id': 11}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_PROJECT_REQUIRED
    assert result.field_name == 'project_id'
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_PROJECT_REQUIRED


def test_g2_task_belongs_to_other_project():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_project(ds, 2, 'standard')
    _add_task(ds, 11, 1)
    payload = {'project_id': 2, 'project_task_id': 11}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_PROJECT_MISMATCH
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_PROJECT_MISMATCH


def test_g2_missing_task_rejected_on_both_entries():
    """O3-2 行为变更：任务不存在由「放行」改为「拒绝」，两入口一致。"""
    ds = _ds()
    _add_project(ds, 1, 'standard')
    payload = {'project_id': 1, 'project_task_id': 99}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_PROJECT_MISMATCH
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_PROJECT_MISMATCH


# ------------------------------------------------------------------ G3


def test_g3_non_activity_task_rejected():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_task(ds, 11, 1, task_type='standard_operation')
    payload = {'project_id': 1, 'project_task_id': 11}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_NOT_EXECUTABLE
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_NOT_EXECUTABLE


def test_g3_terminal_task_rejected():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_task(ds, 11, 1, status='done')
    payload = {'project_id': 1, 'project_task_id': 11}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_NOT_EXECUTABLE
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_NOT_EXECUTABLE


# ------------------------------------------------------------------ G4


def test_g4_engineered_project_requires_task():
    ds = _ds()
    _add_project(ds, 1, 'engineered')
    _add_task(ds, 11, 1)
    _add_task(ds, 12, 1)
    payload = {'project_id': 1}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_TASK_REQUIRED
    assert result.field_name == 'project_task_id'
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload)
    assert exc.value.rule == ptg.RULE_TASK_REQUIRED


def test_g4_standard_project_exempt():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    payload = {'project_id': 1}
    assert _declarative(ds, payload).ok
    assert _service_call(ds, payload) == {
        'project_id': 1, 'project_task_id': None}


# ------------------------------------------------------------------ G5


def test_g5_locked_blocks_task_change():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_task(ds, 11, 1)
    _add_task(ds, 12, 1)
    old = {'id': 1, 'status': 'released', 'project_id': 1,
           'project_task_id': 11}
    payload = {'project_task_id': 12}
    result = _declarative(ds, payload, old=old)
    assert not result.ok and result.rule == ptg.RULE_TASK_LOCKED
    assert result.field_name == 'project_task_id'
    with pytest.raises(WorkOrderError) as exc:
        _service_call(ds, payload, old=old)
    assert exc.value.rule == ptg.RULE_TASK_LOCKED


def test_g5_locked_same_value_allowed():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_task(ds, 11, 1)
    old = {'id': 1, 'status': 'released', 'project_id': 1,
           'project_task_id': 11}
    assert _declarative(ds, {}, old=old).ok
    assert _service_call(ds, {}, old=old)['project_task_id'] == 11


# ------------------------------------------------------------------ S1


def test_s1_source_project_mismatch():
    ds = _ds()
    _add_project(ds, 1, 'standard')
    _add_project(ds, 8, 'standard')
    _add_task(ds, 11, 1)
    payload = {'source_demand_type': 'project_task',
               'source_demand_id': 11, 'project_id': 8}
    result = _declarative(ds, payload)
    assert not result.ok and result.rule == ptg.RULE_SOURCE_MISMATCH
    assert result.field_name == 'project_id'
    # 服务路径（_prepare_production）以同一函数校验来源一致性
    checked = ptg.check_assignment(
        ds, ptg.Assignment(project_id=8),
        source={'project_id': 1, 'demand_type': 'project_task',
                'demand_id': 11})
    assert not checked.ok and checked.rule == ptg.RULE_SOURCE_MISMATCH


# ------------------------------------------------------------- 派生（Resolve）


def test_resolve_payload_wins_over_source():
    assignment = ptg.resolve_assignment(
        None, {'project_id': 2, 'project_task_id': 12},
        source={'project_id': 1, 'project_task_id': 11,
                'demand_type': 'project_task', 'demand_id': 11})
    assert (assignment.project_id, assignment.project_task_id) == (2, 12)
    assert assignment.derived_from == 'manual'


def test_resolve_derives_from_demand():
    assignment = ptg.resolve_assignment(
        None, {},
        source={'project_id': 1, 'project_task_id': 11,
                'order_line_id': 100, 'demand_type': 'project_task',
                'demand_id': 11})
    assert (assignment.project_id, assignment.project_task_id) == (1, 11)
    assert assignment.order_line_id == 100
    assert assignment.derived_from == 'demand:project_task:11'


def test_resolve_conflict_reported_by_check():
    source = {'project_id': 1, 'demand_type': 'project_task', 'demand_id': 11}
    assignment = ptg.resolve_assignment(None, {'project_id': 8}, source=source)
    assert assignment.project_id == 8
    result = ptg.check_assignment(None, assignment, source=source)
    assert not result.ok and result.rule == ptg.RULE_SOURCE_MISMATCH


def test_resolve_schedule_derivation_is_idempotent():
    source = {'schedule_id': 5, 'order_line_id': 100}
    first = ptg.resolve_assignment(None, {}, source=source)
    second = ptg.resolve_assignment(None, {}, source=source)
    assert first == second
    assert first.order_line_id == 100
    assert first.derived_from == 'schedule:5'


# ------------------------------------------------------- YAML params 单一真源


def test_yaml_params_declare_only_field_names():
    path = Path(__file__).resolve().parents[3] / 'schemas' / 'work_order.yaml'
    document = yaml.safe_load(path.read_text(encoding='utf-8'))
    entry = next(item for item in document['guards']
                 if item['name'] == 'work_order_project_task_same_project')
    assert entry['actions'] == ['crud_create', 'crud_update']
    assert entry['params'] == _PARAMS

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
