# -*- coding: utf-8 -*-
"""服务工单 / SLA 服务测试（B6 验收第 1-6、8 条）

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md
      §10.5 对象模型 / §10.6 状态机与 SLA 规则 / §10.7 接线 / §10.10 B6 验收

测试策略:
  · 内存 SQLite 真 SQL：SLA 里程碑、暂停顺延、结算回写都依赖真 SQL 才能验
  · 业务日历用 `calendars`（周模式）+ `calendar_days`（例外日）两张真表
"""

import contextlib
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.asset_rule_codes import (
    RULES,
    WO_FAILURE_CODE_INVALID,
    WO_FAILURE_CODE_REQUIRED,
    WO_ISSUE_NOT_RELEASED,
    WO_OVER_BUDGET_APPROVAL_REQUIRED,
    WO_OVER_ISSUE_APPROVAL_REQUIRED,
    WO_OVER_ISSUE_REASON,
    WO_RELEASE_EQUIPMENT_RETIRED,
    WO_RELEASE_SPARE_NOT_RESERVED,
    WO_TECO_COUNT_POINT_PENDING,
)
from meta.core.asset_rule_params import (
    PARAM_BUDGET_CONTROL_MODE,
    PARAM_BUDGET_OVERRUN_TOLERANCE_PCT,
    PARAM_FAILURE_CODE_ENFORCED,
    PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
)
from meta.tests.shared.schema_subset import create_tables
from meta.services.work_order_service import (
    MILESTONE_FIRST_RESPONSE,
    MILESTONE_RESOLUTION,
    SERVICE_STATUS_COMPLETED,
    SPARE_SHORTAGE_EVENT,
    STATUS_IN_PROGRESS,
    STATUS_RESOLVED,
    STATUS_WAITING,
    WorkOrderError,
    WorkOrderService,
)

_ORDER_ID = 10
_ORDER_LINE_ID = 100
_SCHEDULE_ID = 1

_SCHEMA = """
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_id INTEGER,
    schedule_kind TEXT,
    promised_date TEXT,
    status TEXT,
    updated_at TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    fulfillment_status TEXT DEFAULT 'not_started',
    updated_at TEXT
);
CREATE TABLE calendars (
    id INTEGER PRIMARY KEY,
    day_mask_mon INTEGER DEFAULT 1,
    day_mask_tue INTEGER DEFAULT 1,
    day_mask_wed INTEGER DEFAULT 1,
    day_mask_thu INTEGER DEFAULT 1,
    day_mask_fri INTEGER DEFAULT 1,
    day_mask_sat INTEGER DEFAULT 0,
    day_mask_sun INTEGER DEFAULT 0
);
CREATE TABLE calendar_days (
    id INTEGER PRIMARY KEY,
    calendar_id INTEGER,
    date TEXT,
    day_type TEXT
);
CREATE TABLE sla_coverages (
    id INTEGER PRIMARY KEY,
    name TEXT,
    org_id INTEGER,
    calendar_id INTEGER,
    start_date TEXT,
    end_date TEXT,
    active INTEGER DEFAULT 1
);
CREATE TABLE sla_coverage_rules (
    id INTEGER PRIMARY KEY,
    coverage_id INTEGER,
    severity TEXT,
    channel TEXT,
    first_response_minutes INTEGER,
    first_response_warn_minutes INTEGER,
    resolution_minutes INTEGER,
    resolution_warn_minutes INTEGER,
    seq INTEGER DEFAULT 0
);
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_no TEXT,
    order_type TEXT,
    schedule_id INTEGER,
    order_id INTEGER,
    order_line_id INTEGER,
    customer_account_id INTEGER,
    project_id INTEGER,
    severity TEXT,
    channel TEXT,
    status TEXT,
    coverage_id INTEGER,
    asset_ref TEXT,
    source_demand_type TEXT,
    source_demand_id INTEGER,
    equipment_id INTEGER,
    opened_at TEXT,
    first_response_at TEXT,
    resolved_at TEXT,
    released_at TEXT,
    technically_completed_at TEXT,
    teco_override_reason TEXT,
    failure_code TEXT,
    budget_amount REAL,
    budget_override_task_id TEXT,
    closed_at TEXT,
    cost_finalized_at TEXT,
    finalized_by TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    budget_amount REAL
);
CREATE TABLE work_order_cost (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    total_actual_amount REAL DEFAULT 0,
    as_of TEXT
);
CREATE TABLE sla_milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    project_id INTEGER,
    milestone_type TEXT,
    state TEXT,
    due_at TEXT,
    warn_at TEXT,
    started_at TEXT,
    paused_total_minutes INTEGER DEFAULT 0,
    completed_at TEXT,
    warned_at TEXT,
    breached_at TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE service_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    event_type TEXT,
    occurred_at TEXT,
    actor TEXT,
    payload TEXT,
    note TEXT,
    created_at TEXT
);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    seq INTEGER,
    operation_name TEXT,
    count_point INTEGER NOT NULL DEFAULT 0,
    status TEXT DEFAULT 'pending'
);
CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type TEXT,
    object_id INTEGER,
    event_type TEXT,
    changed_fields TEXT,
    old_values TEXT,
    new_values TEXT,
    payload TEXT,
    channels TEXT,
    status TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TEXT,
    delivered_at TEXT,
    audit_log_id INTEGER,
    retention_until TEXT
);
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY,
    lifecycle_status TEXT
);
CREATE TABLE work_order_components (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    component_item_id INTEGER,
    qty_required REAL,
    qty_issued REAL NOT NULL DEFAULT 0,
    qty_returned REAL NOT NULL DEFAULT 0,
    qty_issued_opening REAL NOT NULL DEFAULT 0,
    optional_flag INTEGER NOT NULL DEFAULT 0,
    deviation_reason TEXT,
    issue_unit_cost REAL,
    issue_cost_amount REAL NOT NULL DEFAULT 0,
    over_issue_task_id TEXT,
    updated_at TEXT
);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    parent_code TEXT,
    is_active INTEGER DEFAULT 1,
    UNIQUE(enum_type_id, code)
);
CREATE TABLE rule_traces (
    id INTEGER PRIMARY KEY,
    trace_id TEXT,
    rule_key TEXT,
    violation_code TEXT,
    object_type TEXT,
    object_id INTEGER,
    decision TEXT,
    parameter_code TEXT,
    parameter_value TEXT,
    inputs_json TEXT,
    message TEXT,
    actor TEXT,
    created_at TEXT
);
"""


class _MemDS:
    """sqlite3 连接 → DataSource 形状（execute 返回 cursor 以取 lastrowid）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))

    def update(self, table, id_value, data):
        cols = list(data.keys())
        self.conn.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % c for c in cols)),
            [data[c] for c in cols] + [id_value])
        return True

    def insert(self, table, data):
        """ChangeNotificationService.publish_event 的最小写入口。"""
        cols = list(data.keys())
        cursor = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join(['?'] * len(cols))),
            [data[c] for c in cols]
        )
        return cursor.lastrowid

    @contextlib.contextmanager
    def transaction(self):
        """B1：领/退料过账与数量投影同事务；内存库用 SAVEPOINT 模拟嵌套。"""
        self.conn.execute('SAVEPOINT wo_b1')
        try:
            yield self
        except Exception:
            self.conn.execute('ROLLBACK TO wo_b1')
            self.conn.execute('RELEASE wo_b1')
            raise
        self.conn.execute('RELEASE wo_b1')


def _db():
    # B1（v513）：领/退料强制过账 ⇒ 夹具必须是带库存内核的库；
    # 主数据/库存表/参数由 inventory_test_doubles 单一来源提供。
    from meta.tests.inventory_test_doubles import (
        build_db, seed, seed_wo_issue_types, set_allow_negative)

    conn = build_db()
    conn.executescript(_SCHEMA)
    # 审批待办（超领审批）用 canonical tasks 表，避免手搓列再次漂移
    create_tables(conn, ('tasks', 'inventory_issue_lines'))
    conn.execute('ALTER TABLE items ADD COLUMN item_group_id INTEGER')
    seed_wo_issue_types(conn)
    seed(conn)
    # 组件物料：领料用例固定 component_item_id=501（过账需要 base_uom）
    conn.execute(
        'INSERT OR IGNORE INTO items (id, code, name, status, base_uom) '
        "VALUES (501, 'ITEM501', '组件501', 'active', 3)")
    conn.commit()
    # 组织兜底：仅保留 1 个活跃组织，领料可自动解析 org（多组织不猜）
    conn.execute('DELETE FROM orgs WHERE id = 2')
    # 精简预留表（canonical 版带 reservation_no 等必填列，单测只需要这几个）
    conn.executescript('''
DROP TABLE inventory_reservations;
CREATE TABLE inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    demand_object_type TEXT,
    demand_object_id INTEGER,
    qty_reserved REAL DEFAULT 0,
    qty_fulfilled REAL DEFAULT 0,
    status TEXT DEFAULT 'open',
    org_id INTEGER,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    source_line_id INTEGER,
    remark TEXT,
    updated_at TEXT
);
''')
    conn.commit()
    # 领料出库不校验现存（负库存由库存内核自有测试覆盖）
    set_allow_negative(conn, True)
    return conn


def _svc(conn):
    return WorkOrderService(_MemDS(conn))


def _add_schedule(conn, sid=_SCHEDULE_ID, oid=_ORDER_ID,
                  lid=_ORDER_LINE_ID, kind='service', status='planned'):
    conn.execute(
        'INSERT INTO sales_order_schedules (id, order_id, line_id, '
        'schedule_kind, promised_date, status) VALUES (?, ?, ?, ?, ?, ?)',
        [sid, oid, lid, kind, '2026-10-30', status])


def _add_order_line(conn, lid=_ORDER_LINE_ID, oid=_ORDER_ID,
                    fulfillment_status='not_started'):
    conn.execute(
        'INSERT INTO sales_order_lines (id, order_id, fulfillment_status) '
        'VALUES (?, ?, ?)', [lid, oid, fulfillment_status])


def _add_calendar(conn, cid=1, sat=0, sun=0):
    conn.execute(
        'INSERT INTO calendars (id, day_mask_sat, day_mask_sun) VALUES (?, ?, ?)',
        [cid, sat, sun])


def _add_calendar_day(conn, cid=1, date='', day_type='holiday'):
    conn.execute(
        'INSERT INTO calendar_days (calendar_id, date, day_type) VALUES (?, ?, ?)',
        [cid, date, day_type])


def _add_coverage(conn, cid=1, calendar_id=None, name=None,
                  active=1, start=None, end=None, org_id=None):
    conn.execute(
        'INSERT INTO sla_coverages (id, name, org_id, calendar_id, '
        'start_date, end_date, active) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [cid, name or '覆盖 %s' % cid, org_id, calendar_id, start, end, active])
    return cid


def _add_rule(conn, rid=1, coverage_id=1, severity='high', channel=None,
              first=60, first_warn=15, resolution=480, resolution_warn=60,
              seq=0):
    conn.execute(
        'INSERT INTO sla_coverage_rules (id, coverage_id, severity, channel, '
        'first_response_minutes, first_response_warn_minutes, '
        'resolution_minutes, resolution_warn_minutes, seq) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [rid, coverage_id, severity, channel, first, first_warn,
         resolution, resolution_warn, seq])
    return rid


def _with_rule(conn, **rule):
    """服务计划行 + 日历 + 单条覆盖规则的标准夹具。"""
    _add_schedule(conn)
    _add_calendar(conn, 1)
    cov = _add_coverage(conn, calendar_id=1)
    _add_rule(conn, coverage_id=cov, **rule)
    return cov


def _value(conn, sql, params=None):
    row = conn.execute(sql, list(params or [])).fetchone()
    return row[0] if row else None


def _assert_block_trace(conn, code):
    """断言该违规码恰好落 1 行 block trace，且 rule_key 取自 RULES 单一来源。"""
    rows = conn.execute(
        "SELECT rule_key FROM rule_traces WHERE violation_code = ? "
        "AND decision = 'block'", [code]).fetchall()
    assert len(rows) == 1, '期望 1 行 block trace，实际 %s 行' % len(rows)
    assert rows[0][0] == RULES[code]['rule_key']


def _milestones(conn, wo_id):
    rows = conn.execute(
        'SELECT milestone_type, state, due_at, warn_at, paused_total_minutes '
        'FROM sla_milestones WHERE work_order_id = ?', [wo_id]).fetchall()
    return {row[0]: {'state': row[1], 'due_at': row[2], 'warn_at': row[3],
                     'paused_total_minutes': row[4]} for row in rows}


def _events(conn, wo_id):
    return [row[0] for row in conn.execute(
        'SELECT event_type FROM service_events WHERE work_order_id = ? '
        'ORDER BY id', [wo_id]).fetchall()]


def _create(svc, **over):
    payload = {'schedule_id': _SCHEDULE_ID, 'severity': 'high',
               'opened_at': '2026-10-30 09:00:00'}
    payload.update(over)
    return svc.create_work_order(payload)


# ---------------- R-ST-0 挂载点 ----------------

def test_schedule_id_required():
    conn = _db()
    with pytest.raises(WorkOrderError) as exc:
        WorkOrderService(_MemDS(conn)).create_work_order({'severity': 'high'})
    assert exc.value.rule == 'ST_SCHEDULE_INVALID'
    assert exc.value.field_name == 'schedule_id'


def test_schedule_must_be_service_kind():
    conn = _db()
    _add_schedule(conn, kind='delivery')
    with pytest.raises(WorkOrderError) as exc:
        _create(_svc(conn))
    assert exc.value.rule == 'ST_SCHEDULE_INVALID'


def test_severity_required():
    conn = _db()
    _add_schedule(conn)
    with pytest.raises(WorkOrderError) as exc:
        _create(_svc(conn), severity=None)
    assert exc.value.rule == 'SLA_SEVERITY_REQUIRED'


def test_create_ignores_payload_status():
    """状态只能由命令迁移：创建期即使传 status 也固定 New。"""
    conn = _db()
    _with_rule(conn)
    result = _create(_svc(conn), status='Closed')

    assert result['status'] == 'New'
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [result['id']]) == 'New'


# ---------------- P2：售后类型复用 service 路径 + 项目归集 ----------------

@pytest.mark.parametrize('order_type', ['repair', 'install', 'maintenance'])
def test_after_sales_types_use_service_path(order_type):
    """G9：维修 / 安装 / 保养按 service 路径复用（同挂计划行、同走 SLA）。"""
    conn = _db()
    _with_rule(conn)
    result = _create(_svc(conn), order_type=order_type)
    assert _value(conn, 'SELECT order_type FROM work_orders WHERE id = ?',
                  [result['id']]) == order_type
    assert len(result['sla']['milestones']) == 2


def test_project_id_snapshots_into_work_order_and_milestones():
    """D3：工单 project_id 落库，并快照进 SLA 里程碑（供项目 360 / SLA 汇总）。"""
    conn = _db()
    _with_rule(conn)
    result = _create(_svc(conn), project_id=7)
    assert _value(conn, 'SELECT project_id FROM work_orders WHERE id = ?',
                  [result['id']]) == 7
    rows = conn.execute(
        'SELECT project_id FROM sla_milestones WHERE work_order_id = ?',
        [result['id']]).fetchall()
    assert {row[0] for row in rows} == {7}


def test_project_id_stays_null_when_not_provided():
    conn = _db()
    _with_rule(conn)
    result = _create(_svc(conn))
    assert _value(conn, 'SELECT project_id FROM work_orders WHERE id = ?',
                  [result['id']]) is None
    rows = conn.execute(
        'SELECT project_id FROM sla_milestones WHERE work_order_id = ?',
        [result['id']]).fetchall()
    assert {row[0] for row in rows} == {None}


# ---------------- 1. 单规则命中 ----------------

def test_single_rule_creates_two_milestones():
    conn = _db()
    cov = _with_rule(conn)
    result = _create(_svc(conn))

    assert result['sla']['code'] is None
    assert result['sla']['coverage_id'] == cov
    milestones = {m['milestone_type']: m for m in result['sla']['milestones']}
    assert set(milestones) == {MILESTONE_FIRST_RESPONSE, MILESTONE_RESOLUTION}
    assert milestones[MILESTONE_FIRST_RESPONSE]['due_at'] == '2026-10-30 10:00:00'
    assert milestones[MILESTONE_FIRST_RESPONSE]['warn_at'] == '2026-10-30 09:45:00'
    assert milestones[MILESTONE_RESOLUTION]['due_at'] == '2026-10-30 17:00:00'
    assert _value(conn,
                  'SELECT coverage_id FROM work_orders WHERE id = ?',
                  [result['id']]) == cov


# ---------------- 2. 多规则 / 无规则 → 歧义 ----------------

def test_multiple_rule_hits_are_ambiguous():
    conn = _db()
    _add_schedule(conn)
    cov_a = _add_coverage(conn, 1)
    _add_rule(conn, rid=1, coverage_id=cov_a)
    cov_b = _add_coverage(conn, 2)
    _add_rule(conn, rid=2, coverage_id=cov_b)

    result = _create(_svc(conn))

    assert result['sla']['code'] == 'SLA_RULE_AMBIGUOUS'
    assert result['sla']['reason'] == 'multiple_rules'
    assert result['sla']['milestones'] == []
    assert len(result['sla']['candidates']) == 2
    assert _value(conn,
                  'SELECT coverage_id FROM work_orders WHERE id = ?',
                  [result['id']]) is None
    assert 'sla_trace' in _events(conn, result['id'])


def test_no_rule_hit_is_ambiguous():
    conn = _db()
    _add_schedule(conn)
    cov = _add_coverage(conn, 1)
    _add_rule(conn, coverage_id=cov, severity='low')

    result = _create(_svc(conn))

    assert result['sla']['code'] == 'SLA_RULE_AMBIGUOUS'
    assert result['sla']['reason'] == 'no_rule'
    assert result['sla']['milestones'] == []
    assert 'sla_trace' in _events(conn, result['id'])


# ---------------- 3. 警告阈值 ----------------

def test_warn_threshold_becomes_warned_then_breached():
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']

    svc.recompute_milestones(wo_id, now='2026-10-30 09:50:00')
    milestones = _milestones(conn, wo_id)
    # 首响 warn_at 09:45 已过、due_at 10:00 未到 → Warned
    assert milestones[MILESTONE_FIRST_RESPONSE]['state'] == 'Warned'
    # 解决 warn_at 16:00 未到 → 仍 Running
    assert milestones[MILESTONE_RESOLUTION]['state'] == 'Running'

    svc.recompute_milestones(wo_id, now='2026-10-30 10:05:00')
    assert _milestones(conn, wo_id)[MILESTONE_FIRST_RESPONSE]['state'] == 'Breached'


# ---------------- 4. 暂停 / 恢复顺延 ----------------

def test_pause_and_resume_shifts_due_at():
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    conn.execute('UPDATE work_orders SET status = ? WHERE id = ?',
                 [STATUS_IN_PROGRESS, wo_id])

    paused = svc.pause(wo_id, now='2026-10-30 10:30:00')
    assert paused['status'] == STATUS_WAITING
    for milestone in _milestones(conn, wo_id).values():
        assert milestone['state'] == 'Paused'

    resumed = svc.resume(wo_id, now='2026-10-30 11:00:00')
    assert resumed['paused_minutes'] == 30
    milestones = _milestones(conn, wo_id)
    first = milestones[MILESTONE_FIRST_RESPONSE]
    assert first['state'] == 'Running'
    assert first['paused_total_minutes'] == 30
    assert first['due_at'] == '2026-10-30 10:30:00'
    assert first['warn_at'] == '2026-10-30 10:15:00'
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [wo_id]) == STATUS_IN_PROGRESS


# ---------------- 5. resolve 结算 ----------------

def test_resolve_settles_milestone_and_completes_schedule():
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']

    out = svc.resolve_event(wo_id, occurred_at='2026-10-30 12:00:00')

    assert out['status'] == STATUS_RESOLVED
    assert out['milestone_state'] == 'Met'
    assert out['schedule_status'] == 'completed'
    milestones = _milestones(conn, wo_id)
    assert milestones[MILESTONE_RESOLUTION]['state'] == 'Met'
    assert _value(conn, 'SELECT status FROM sales_order_schedules WHERE id = ?',
                  [_SCHEDULE_ID]) == 'completed'
    assert svc.derive_service_status(_ORDER_ID) == SERVICE_STATUS_COMPLETED
    assert 'resolve' in _events(conn, wo_id)
    assert _value(conn,
                  "SELECT COUNT(*) FROM change_events WHERE object_type = "
                  "'work_order' AND event_type = 'state_changed'") >= 1

    again = svc.resolve_event(wo_id, occurred_at='2026-10-30 12:30:00')
    assert again['already_resolved'] is True


def test_resolve_after_due_is_breached():
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)

    out = svc.resolve_event(result['id'], occurred_at='2026-10-30 18:00:00')

    assert out['milestone_state'] == 'Breached'


def _add_operation(conn, wo_id, seq=1, name='拆检', count_point=1,
                   status='pending'):
    conn.execute(
        'INSERT INTO work_order_operations (work_order_id, seq, '
        'operation_name, count_point, status) VALUES (?, ?, ?, ?, ?)',
        [wo_id, seq, name, count_point, status])


def test_resolve_blocked_by_pending_count_point():
    """G2：count point 工序未确认时禁止技术完成。"""
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=1)

    with pytest.raises(WorkOrderError) as exc:
        svc.resolve_event(wo_id, occurred_at='2026-10-30 12:00:00')

    assert exc.value.rule == WO_TECO_COUNT_POINT_PENDING
    assert exc.value.field_name == 'operations'
    assert exc.value.details['pending'][0]['operation'] == '拆检'
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [wo_id]) == 'New'
    assert 'resolve' not in _events(conn, wo_id)
    _assert_block_trace(conn, WO_TECO_COUNT_POINT_PENDING)


def test_resolve_passes_when_count_point_confirmed():
    """G2：count point 已确认（非 count point 工序不阻断）→ 允许技术完成。"""
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=1,
                   status='completed')
    _add_operation(conn, wo_id, seq=2, name='清理', count_point=0)

    out = svc.resolve_event(wo_id, occurred_at='2026-10-30 12:00:00')

    assert out['status'] == STATUS_RESOLVED
    assert _value(
        conn, 'SELECT technically_completed_at FROM work_orders WHERE id = ?',
        [wo_id]) == '2026-10-30 12:00:00'


def test_resolve_override_with_reason_records_trace():
    """G2 / I18：填 override_reason 时允许强制技术完成，并留痕。"""
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=1)

    out = svc.resolve_event(wo_id, occurred_at='2026-10-30 12:00:00',
                            override_reason='客户催单，工序后补确认')

    assert out['status'] == STATUS_RESOLVED
    assert _value(
        conn, 'SELECT teco_override_reason FROM work_orders WHERE id = ?',
        [wo_id]) == '客户催单，工序后补确认'
    assert _value(
        conn, "SELECT COUNT(*) FROM change_events WHERE event_type = "
        "'teco_overridden'", []) == 1


def _add_equipment(conn, equipment_id=500, lifecycle_status='RETIRED'):
    conn.execute(
        'INSERT INTO equipment (id, lifecycle_status) VALUES (?, ?)',
        [equipment_id, lifecycle_status])


def test_start_blocked_by_retired_equipment():
    """G1：设备已退役时禁止释放工单。"""
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=0,
                   status='completed')
    _add_equipment(conn, 500, 'RETIRED')
    conn.execute('UPDATE work_orders SET equipment_id = 500 WHERE id = ?',
                 [wo_id])

    with pytest.raises(WorkOrderError) as exc:
        svc.start_work_order(wo_id)

    assert exc.value.rule == WO_RELEASE_EQUIPMENT_RETIRED
    assert exc.value.details['lifecycle_status'] == 'RETIRED'
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [wo_id]) == 'New'
    _assert_block_trace(conn, WO_RELEASE_EQUIPMENT_RETIRED)


def test_start_passes_for_active_equipment():
    """G1：设备状态正常时不阻断释放。"""
    conn = _db()
    _with_rule(conn)
    svc = _svc(conn)
    result = _create(svc)
    wo_id = result['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=0,
                   status='completed')
    _add_equipment(conn, 501, 'ACTIVE')
    conn.execute('UPDATE work_orders SET equipment_id = 501 WHERE id = ?',
                 [wo_id])

    out = svc.start_work_order(wo_id)

    assert out['status'] == STATUS_IN_PROGRESS
    assert _value(conn, 'SELECT released_at FROM work_orders WHERE id = ?',
                  [wo_id]) is not None


# ---------------- 6. 正交断言 ----------------

def test_resolve_does_not_touch_fulfillment_status():
    conn = _db()
    _with_rule(conn)
    _add_order_line(conn, fulfillment_status='not_started')
    # 同订单行还有一条 delivery 计划行，resolve 不得改动它
    _add_schedule(conn, sid=2, kind='delivery', status='confirmed')
    svc = _svc(conn)
    result = _create(svc)

    svc.resolve_event(result['id'], occurred_at='2026-10-30 12:00:00')

    assert _value(conn,
                  'SELECT fulfillment_status FROM sales_order_lines WHERE id = ?',
                  [_ORDER_LINE_ID]) == 'not_started'
    assert _value(conn, 'SELECT status FROM sales_order_schedules WHERE id = ?',
                  [2]) == 'confirmed'
    # 服务维度已全部完成，履约维度仍 not_started（两个状态正交成立）
    assert svc.derive_service_status(_ORDER_ID) == SERVICE_STATUS_COMPLETED


# ---------------- 8. 跨周末 / 节假日 ----------------

def test_due_at_skips_weekend_and_holiday():
    conn = _db()
    _add_calendar(conn, 1)
    # 2026-10-31（周六）调休上班；2026-11-02（周一）法定假日
    _add_calendar_day(conn, 1, '2026-10-31', 'workday')
    _add_calendar_day(conn, 1, '2026-11-02', 'holiday')
    svc = _svc(conn)

    # 周五 09:00 起 1000 业务分钟：周五 480 + 周六 480 + 周日跳过 +
    # 周一假日跳过 → 周二 09:00 再推 40 分钟
    assert svc.compute_due_at('2026-10-30 09:00:00', 1000, 1) \
        == '2026-11-03 09:40:00'
    # 同一输入重复计算结果一致（无时区换算，业务时间恒为本地口径）
    assert svc.compute_due_at('2026-10-30 09:00:00', 1000, 1) \
        == '2026-11-03 09:40:00'


# ───────────────────────────── G6 领料入账 / 超领容差

def _add_production_work_order(conn, wo_id=1,
                               released_at='2026-01-01 09:00:00',
                               budget=None, project_id=None):
    conn.execute(
        'INSERT INTO work_orders (id, work_order_no, order_type, status, '
        'released_at, budget_amount, project_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [wo_id, 'WO-%d' % wo_id, 'production', 'In Progress', released_at,
         budget, project_id])
    conn.commit()
    return wo_id


def _add_project(conn, project_id=7, budget=None):
    conn.execute('INSERT INTO projects (id, budget_amount) VALUES (?, ?)',
                 [project_id, budget])
    conn.commit()
    return project_id


def _add_component(conn, wo_id=1, component_id=900, required=10,
                   issued=0, returned=0):
    conn.execute(
        'INSERT INTO work_order_components (id, work_order_id,'
        ' component_item_id, qty_required, qty_issued, qty_returned,'
        ' issue_cost_amount, updated_at)'
        ' VALUES (?, ?, 501, ?, ?, ?, 0, ?)',
        [component_id, wo_id, required, issued, returned,
         '2026-01-01 09:00:00'])
    conn.commit()
    return component_id


def _component(conn, component_id=900):
    cur = conn.execute(
        'SELECT qty_issued, deviation_reason, issue_cost_amount '
        'FROM work_order_components WHERE id = ?', [component_id])
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, cur.fetchone()))


def test_component_issue_blocked_when_work_order_not_released():
    conn = _db()
    _add_production_work_order(conn, released_at=None)
    _add_component(conn)
    with pytest.raises(WorkOrderError) as exc:
        _svc(conn).record_component_issue(1, 900, 1)
    assert exc.value.rule == WO_ISSUE_NOT_RELEASED
    assert _component(conn)['qty_issued'] == 0
    _assert_block_trace(conn, WO_ISSUE_NOT_RELEASED)


def test_component_issue_within_required_updates_component():
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    result = _svc(conn).record_component_issue(1, 900, 10, unit_cost=2.5)
    assert result['over_tolerance'] is False
    component = _component(conn)
    assert component['qty_issued'] == 10
    assert component['issue_cost_amount'] == 25.0


def test_component_issue_over_tolerance_requires_reason():
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    with pytest.raises(WorkOrderError) as exc:
        _svc(conn).record_component_issue(1, 900, 11)
    assert exc.value.rule == WO_OVER_ISSUE_REASON
    assert exc.value.details['cap'] == 10
    assert _component(conn)['qty_issued'] == 0
    _assert_block_trace(conn, WO_OVER_ISSUE_REASON)


def test_component_issue_over_tolerance_with_reason_records_event():
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    result = _svc(conn).record_component_issue(
        1, 900, 11, deviation_reason='备件损坏返工')
    assert result['over_tolerance'] is True
    assert result['approval_required'] is True
    component = _component(conn)
    assert component['qty_issued'] == 11
    assert component['deviation_reason'] == '备件损坏返工'
    assert _value(
        conn, 'SELECT COUNT(*) FROM change_events WHERE event_type = ?',
        ['work_order.over_issue']) == 1


def test_component_issue_tolerance_parameter_raises_cap(monkeypatch):
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    svc = _svc(conn)
    # 容差调到 20%：领 11 件落在容差内，不再要求超领原因
    monkeypatch.setattr(svc, '_rule_parameter', lambda code, default: 20)
    result = svc.record_component_issue(1, 900, 11)
    assert result['over_tolerance'] is False
    assert result['approval_required'] is False


def _enable_over_issue_approval(monkeypatch, svc):
    """只把超领审批开关置 true，其余参数保持默认（容差 0）。"""
    monkeypatch.setattr(
        svc, '_rule_parameter_with_dims',
        lambda code, default, dims: True
        if code == PARAM_OVER_ISSUE_APPROVAL_REQUIRED else default)


def test_over_issue_requires_approval_task_when_enabled(monkeypatch):
    """参数开启：超容差领料建审批任务并回写组件，本次不入账。"""
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    svc = _svc(conn)
    _enable_over_issue_approval(monkeypatch, svc)

    with pytest.raises(WorkOrderError) as exc:
        svc.record_component_issue(1, 900, 11,
                                   deviation_reason='备件损坏返工',
                                   actor='tester')
    assert exc.value.rule == WO_OVER_ISSUE_APPROVAL_REQUIRED
    assert exc.value.details['policy'] == 'WO_OVER_ISSUE'

    task_id = _value(
        conn, 'SELECT over_issue_task_id FROM work_order_components WHERE id = ?',
        [900])
    assert task_id
    assert exc.value.details['task_id'] == task_id
    assert _value(conn, 'SELECT status FROM tasks WHERE id = ?',
                  [task_id]) == 'waiting_approval'
    assert _value(conn, "SELECT doc_ref_type FROM tasks WHERE id = ?",
                  [task_id]) == 'work_order_component'
    # 审批未通过，领料不入账
    assert _component(conn)['qty_issued'] == 0


def test_over_issue_allowed_after_approval_done(monkeypatch):
    """审批任务 status='done' 后，超容差领料正常入账。"""
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    svc = _svc(conn)
    _enable_over_issue_approval(monkeypatch, svc)

    with pytest.raises(WorkOrderError):
        svc.record_component_issue(1, 900, 11, deviation_reason='返工')
    task_id = _value(
        conn, 'SELECT over_issue_task_id FROM work_order_components WHERE id = ?',
        [900])
    conn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", [task_id])

    result = svc.record_component_issue(1, 900, 11, deviation_reason='返工')
    assert result['over_tolerance'] is True
    assert _component(conn)['qty_issued'] == 11
    assert _value(
        conn, 'SELECT COUNT(*) FROM change_events WHERE event_type = ?',
        ['work_order.over_issue']) == 1


def test_issue_qty_projection_overwrites_direct_write():
    """M3-2 → B1：qty_issued 只有投影写入口；越权直写被下一次领料的事实流纠正。"""
    conn = _db()
    _add_production_work_order(conn)
    _add_component(conn, required=10)
    # 模拟历史/越权直写：qty_issued=5 但没有对应库存事务
    conn.execute('UPDATE work_order_components SET qty_issued = 5 WHERE id = 900')
    conn.commit()

    result = _svc(conn).record_component_issue(1, 900, 2)
    # 投影按事实流整列覆盖：5（无事实支撑）+ 2 ≠ 7，实际应为 2
    assert result['qty_issued'] == 2
    assert _component(conn)['qty_issued'] == 2


def test_dims_org_scoped_parameter(monkeypatch):
    """M3-1：规则参数按工单组织分档读取，org 维覆盖默认值生效。"""
    from meta.core.asset_rule_params import PARAM_RELEASE_MIN_OPERATIONS
    from meta.core.asset_rule_codes import WO_RELEASE_MIN_OPERATIONS
    from meta.services.control_parameter_service import (
        ControlParameterResolver,
    )

    conn = _db()
    _add_production_work_order(conn)
    svc = _svc(conn)

    monkeypatch.setattr(
        ControlParameterResolver, '_fetch_defs',
        lambda self: [{'id': 1, 'code': PARAM_RELEASE_MIN_OPERATIONS,
                       'domain': 'procurement', 'value_type': 'int',
                       'default_value': '0', 'status': 'active'}])
    monkeypatch.setattr(
        ControlParameterResolver, '_fetch_values',
        lambda self, include_draft=False: [
            {'id': 10, 'control_parameter_id': 1, 'value': '2',
             'org_id': 7, 'specificity_rank': 1, 'status': 'active'}])

    # 无工序 + 组织 7 覆盖 min_operations=2 → 阻断（默认值 0 本应放行）
    with pytest.raises(WorkOrderError) as exc:
        svc._assert_release_ready({'id': 1, 'org_id': 7}, trace_id='t-dims')
    assert exc.value.rule == WO_RELEASE_MIN_OPERATIONS
    assert exc.value.details['min_operations'] == 2


# ---------------- 预算守卫（批次 6 / v393） ----------------

def _enable_budget(monkeypatch, svc, mode='block', tolerance=0.0):
    def _param(code, default, dims):
        if code == PARAM_BUDGET_CONTROL_MODE:
            return mode
        if code == PARAM_BUDGET_OVERRUN_TOLERANCE_PCT:
            return tolerance
        return default
    monkeypatch.setattr(svc, '_rule_parameter_with_dims', _param)


def _event_types(conn, wo_id=1):
    return [row[0] for row in conn.execute(
        'SELECT event_type FROM service_events WHERE work_order_id = ? '
        'ORDER BY id', [wo_id]).fetchall()]


def test_budget_mode_off_ignores_overrun(monkeypatch):
    """off（默认）：超预算照常入账，不写事件、不建任务。"""
    conn = _db()
    _add_production_work_order(conn, budget=100)
    _add_component(conn, required=100)
    svc = _svc(conn)
    _enable_budget(monkeypatch, svc, mode='off')

    result = svc.record_component_issue(1, 900, 10, unit_cost=50)  # 500 > 100
    assert result['qty_issued'] == 10
    assert _component(conn)['qty_issued'] == 10
    assert _event_types(conn) == []
    assert _value(conn, 'SELECT COUNT(*) FROM tasks') == 0


def test_budget_warn_writes_event_using_project_budget(monkeypatch):
    """warn：工单无预算时回退项目预算，超限写 wo.budget_warn 但不阻断。"""
    conn = _db()
    _add_production_work_order(conn, project_id=7)
    _add_project(conn, 7, budget=100)
    _add_component(conn, required=100)
    svc = _svc(conn)
    _enable_budget(monkeypatch, svc, mode='warn')

    svc.record_component_issue(1, 900, 10, unit_cost=50)
    assert _component(conn)['qty_issued'] == 10
    assert _event_types(conn) == ['wo.budget_warn']
    assert _value(conn, 'SELECT COUNT(*) FROM tasks') == 0


def test_budget_block_creates_approval_task(monkeypatch):
    """block：超出工单预算 → 建 WO_OVER_BUDGET 任务并阻断入账。"""
    conn = _db()
    _add_production_work_order(conn, budget=100)
    _add_component(conn, required=100)
    svc = _svc(conn)
    _enable_budget(monkeypatch, svc, mode='block')

    with pytest.raises(WorkOrderError) as exc:
        svc.record_component_issue(1, 900, 10, unit_cost=50)
    assert exc.value.rule == WO_OVER_BUDGET_APPROVAL_REQUIRED
    assert exc.value.details['scope'] == 'work_order'
    assert exc.value.details['committed'] == 500.0

    task_id = _value(
        conn, 'SELECT budget_override_task_id FROM work_orders WHERE id = ?', [1])
    assert task_id
    assert exc.value.details['task_id'] == task_id
    assert _value(conn, 'SELECT status FROM tasks WHERE id = ?',
                  [task_id]) == 'waiting_approval'
    assert _component(conn)['qty_issued'] == 0


def test_budget_own_budget_wins_and_approval_unlocks(monkeypatch):
    """工单级预算优先于项目预算；审批通过后放行。"""
    conn = _db()
    _add_production_work_order(conn, budget=50, project_id=7)
    _add_project(conn, 7, budget=1000)
    _add_component(conn, required=100)
    svc = _svc(conn)
    _enable_budget(monkeypatch, svc, mode='block')

    # 本单预算 50 优先（项目 1000 不生效），500 超限
    with pytest.raises(WorkOrderError) as exc:
        svc.record_component_issue(1, 900, 10, unit_cost=50)
    assert exc.value.details['budget_limit'] == 50.0

    task_id = _value(
        conn, 'SELECT budget_override_task_id FROM work_orders WHERE id = ?', [1])
    conn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", [task_id])

    svc.record_component_issue(1, 900, 10, unit_cost=50)
    assert _component(conn)['qty_issued'] == 10
    assert _component(conn)['issue_cost_amount'] == 500.0


# ---------------- 故障码门禁（复用平台 enum_types / enum_values 字典） ----------------

def _seed_failure_dictionary(conn):
    """建 FAILURE_CODE 字典：CAUSE（父）→ CAUSE.SEAL（叶子）+ SEAL（独立叶子）。"""
    conn.execute(
        "INSERT INTO enum_types (id, name) VALUES ('FAILURE_CODE', '故障码')")
    type_id = 'FAILURE_CODE'
    conn.execute(
        'INSERT INTO enum_values (enum_type_id, code, name, parent_code, is_active) '
        'VALUES (?, ?, ?, NULL, 1), (?, ?, ?, ?, 1), (?, ?, ?, NULL, 1)',
        [type_id, 'CAUSE', '原因大类',
         type_id, 'CAUSE.SEAL', '密封失效', 'CAUSE',
         type_id, 'SEAL', '密封失效'])


def test_resolve_requires_failure_code_when_enforced(monkeypatch):
    conn = _db()
    _with_rule(conn)
    _seed_failure_dictionary(conn)
    svc = _svc(conn)
    result = _create(svc)
    monkeypatch.setattr(svc, '_rule_parameter_with_dims',
                        lambda code, default, dims: True
                        if code == PARAM_FAILURE_CODE_ENFORCED else default)

    with pytest.raises(WorkOrderError) as exc:
        svc.resolve_event(result['id'], occurred_at='2026-10-30 12:00:00')

    assert exc.value.rule == WO_FAILURE_CODE_REQUIRED
    assert exc.value.field_name == 'failure_code'
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [result['id']]) == 'New'


def test_resolve_rejects_non_leaf_failure_code(monkeypatch):
    conn = _db()
    _with_rule(conn)
    _seed_failure_dictionary(conn)
    svc = _svc(conn)
    result = _create(svc)
    conn.execute('UPDATE work_orders SET failure_code = ? WHERE id = ?',
                 ['CAUSE', result['id']])
    monkeypatch.setattr(svc, '_rule_parameter_with_dims',
                        lambda code, default, dims: True
                        if code == PARAM_FAILURE_CODE_ENFORCED else default)

    with pytest.raises(WorkOrderError) as exc:
        svc.resolve_event(result['id'], occurred_at='2026-10-30 12:00:00')

    assert exc.value.rule == WO_FAILURE_CODE_INVALID
    assert exc.value.details.get('reason') == 'not_leaf'


def test_resolve_accepts_leaf_failure_code(monkeypatch):
    conn = _db()
    _with_rule(conn)
    _seed_failure_dictionary(conn)
    svc = _svc(conn)
    result = _create(svc)
    conn.execute('UPDATE work_orders SET failure_code = ? WHERE id = ?',
                 ['CAUSE.SEAL', result['id']])
    monkeypatch.setattr(svc, '_rule_parameter_with_dims',
                        lambda code, default, dims: True
                        if code == PARAM_FAILURE_CODE_ENFORCED else default)

    out = svc.resolve_event(result['id'], occurred_at='2026-10-30 12:00:00')

    assert out['status'] == STATUS_RESOLVED
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [result['id']]) == STATUS_RESOLVED


# ---------------- 备件预留门禁（G4 / asset.release.require_spare_reservation） ----------------

def _add_spare_component(conn, wo_id, component_id=900, item_id=501,
                         required=10, optional=0):
    conn.execute(
        'INSERT INTO work_order_components (id, work_order_id, component_item_id,'
        ' qty_required, optional_flag) VALUES (?, ?, ?, ?, ?)',
        [component_id, wo_id, item_id, required, optional])
    conn.commit()
    return component_id


def _add_reservation(conn, component_id, reserved=10, fulfilled=0,
                     status='open', org_id=None):
    conn.execute(
        'INSERT INTO inventory_reservations (demand_object_type, '
        'demand_object_id, qty_reserved, qty_fulfilled, status, org_id) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        ['work_order_component', component_id, reserved, fulfilled, status, org_id])
    conn.commit()


def _releasable_work_order(conn):
    """已建单且工序数达标（允许释放）的工单 id。"""
    svc = _svc(conn)
    wo_id = _create(svc)['id']
    _add_operation(conn, wo_id, seq=1, name='拆检', count_point=0,
                   status='completed')
    return svc, wo_id


def test_release_blocked_when_spare_not_reserved(monkeypatch):
    """block：必填组件无预留时阻断释放，details 带缺口清单。"""
    conn = _db()
    _with_rule(conn)
    svc, wo_id = _releasable_work_order(conn)
    _add_spare_component(conn, wo_id, required=10)
    monkeypatch.setattr(svc, '_rule_parameter_with_dims',
                        lambda code, default, dims: 'block')

    with pytest.raises(WorkOrderError) as exc:
        svc.start_work_order(wo_id)

    assert exc.value.rule == WO_RELEASE_SPARE_NOT_RESERVED
    shortage = exc.value.details['shortages'][0]
    assert shortage == {'component_id': 900, 'item_id': 501,
                        'qty_required': 10.0, 'qty_reserved': 0.0}
    assert _value(conn, 'SELECT status FROM work_orders WHERE id = ?',
                  [wo_id]) == 'New'


def test_release_passes_when_spare_check_off():
    """off（默认）：不校验预留，返回值不新增 material_status。"""
    conn = _db()
    _with_rule(conn)
    svc, wo_id = _releasable_work_order(conn)
    _add_spare_component(conn, wo_id, required=10)

    out = svc.start_work_order(wo_id)

    assert out['status'] == STATUS_IN_PROGRESS
    assert 'material_status' not in out
    assert SPARE_SHORTAGE_EVENT not in _events(conn, wo_id)


def test_release_warn_records_shortage_event(monkeypatch):
    """warn：放行但写 wo.material_shortage 事件并返回 material_status=SHORT。"""
    conn = _db()
    _with_rule(conn)
    svc, wo_id = _releasable_work_order(conn)
    _add_spare_component(conn, wo_id, required=10)
    _add_reservation(conn, 900, reserved=4)
    monkeypatch.setattr(svc, '_rule_parameter_with_dims',
                        lambda code, default, dims: 'warn')

    out = svc.start_work_order(wo_id)

    assert out['status'] == STATUS_IN_PROGRESS
    assert out['material_status'] == 'SHORT'
    assert SPARE_SHORTAGE_EVENT in _events(conn, wo_id)
    payload = _value(
        conn, 'SELECT payload FROM service_events WHERE work_order_id = ? '
        'AND event_type = ?', [wo_id, SPARE_SHORTAGE_EVENT])
    assert '"qty_reserved": 4.0' in payload


def test_release_spare_mode_by_item_group_override(monkeypatch):
    """维度覆盖：关键件 item_group 走 block，其余走 warn，只阻断关键件。"""
    conn = _db()
    _with_rule(conn)
    svc, wo_id = _releasable_work_order(conn)
    conn.execute('UPDATE items SET item_group_id = 1 WHERE id = 501')
    conn.execute('INSERT OR REPLACE INTO items (id, item_group_id) VALUES (502, 2)')
    _add_spare_component(conn, wo_id, component_id=900, item_id=501)
    _add_spare_component(conn, wo_id, component_id=901, item_id=502)
    monkeypatch.setattr(
        svc, '_rule_parameter_with_dims',
        lambda code, default, dims: 'block'
        if dims.get('item_group_id') == 1 else 'warn')

    with pytest.raises(WorkOrderError) as exc:
        svc.start_work_order(wo_id)

    assert exc.value.rule == WO_RELEASE_SPARE_NOT_RESERVED
    assert [row['component_id'] for row in exc.value.details['shortages']] == [900]


# --- P2 PG 兼容（批 74）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
