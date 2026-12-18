# -*- coding: utf-8 -*-
"""HCM 计件计量：piece_rate_service 单元测试。

覆盖（spec-hcm-piece-rate-2026-12-11 §8）:
  1 金额计算与四位舍入（ROUND_HALF_UP）
  2 同 origin_key 重复推送只更新不新增
  3 CONFIRMED 后重复推送 → PIECE_RECORD_CONFIRMED_READONLY
  4 冲正：原记录 REVERSED、负数行 CONFIRMED、reversal_of_id 正确
  5 重复冲正 → PIECE_RECORD_ALREADY_REVERSED
  6 冲正行再冲正 → PIECE_REVERSAL_OF_REVERSAL
  7 已导出批次的记录冲正 → PIECE_RECORD_LOCKED
  8 期间计件工资率 = Σamount / (Σminutes/60)，且 rate 不落库
  9 无计件工时 → PIECE_OT_RATE_UNAVAILABLE
  10 导出行 DTO：员工 × 薪资项聚合、负数额自然冲抵
  11 工时口径：time_entry.minutes 优先于入参
  12 工序实例报工上限：等于上限通过、超 1 件拦截、无工序实例 / 无计划量跳过
  13 工序偏差预警：Σ 计件净产量 ≠ qty_confirmed → PIECE_QTY_MISMATCH_OPERATION
  14 计件加班加成：按日/类型切分、倍率缺失 block、HOURLY_RATE 回滚开关、DRAFT 不计入
"""
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

import json

from meta.services.piece_rate_service import (
    ITEM_PIECE_OT_PREMIUM,
    ITEM_PIECE_RATE_AMOUNT,
    ITEM_PIECE_RATE_RETRO,
    STATUS_CONFIRMED,
    STATUS_DRAFT,
    STATUS_REVERSED,
    WARNING_CODE_RULE_AMBIGUOUS,
    PieceQtyLimitError,
    build_piece_ot_premium_lines,
    build_piece_rate_lines,
    compute_amount,
    compute_amount_with_tier,
    compute_overtime_amount,
    compute_piece_ot_premium,
    compute_piece_rate,
    confirm_records,
    derive_on_create_hook,
    explain_price,
    list_piece_rate_warnings,
    piece_minutes_by_employee,
    resolve_unit_price,
    reverse_record,
    retro_upsert,
    save_piece_rate_warnings,
    upsert_from_source,
)

pytestmark = pytest.mark.unit

_SCHEMA = """
CREATE TABLE time_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    minutes INTEGER
);
CREATE TABLE attendance_payroll_inputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    period_start DATE,
    period_end DATE
);
CREATE TABLE attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER,
    item_code VARCHAR(64),
    quantity REAL,
    unit VARCHAR(16),
    amount REAL,
    source_type VARCHAR(32),
    source_id INTEGER
);
CREATE TABLE piece_rate_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    org_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    work_order_id INTEGER,
    work_order_operation_id INTEGER,
    time_entry_id INTEGER,
    source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
    origin_key VARCHAR(120) NOT NULL,
    good_qty REAL NOT NULL,
    defect_qty REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL,
    amount REAL NOT NULL,
    minutes INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    reversal_of_id INTEGER,
    retro_of_id INTEGER,
    rule_id INTEGER,
    rule_version INTEGER,
    price_origin VARCHAR(16) NOT NULL DEFAULT 'INPUT',
    rule_snapshot_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    UNIQUE (tenant_id, origin_key)
);
CREATE TABLE piece_rate_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL,
    work_definition_operation_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    base_price REAL NOT NULL,
    tier_mode VARCHAR(16) NOT NULL DEFAULT 'NONE',
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE piece_rate_rule_tiers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    rule_id INTEGER NOT NULL,
    from_qty REAL NOT NULL,
    factor REAL NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    UNIQUE (tenant_id, rule_id, from_qty)
);
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    work_order_no VARCHAR(32) NOT NULL,
    planned_qty REAL
);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    work_order_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    operation_name VARCHAR(100) NOT NULL,
    qty_confirmed REAL NOT NULL DEFAULT 0,
    work_definition_operation_id INTEGER
);
CREATE TABLE work_definition_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    definition_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    operation_name VARCHAR(128) NOT NULL,
    qty_per REAL NOT NULL DEFAULT 1
);
CREATE TABLE attendance_daily_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    worked_minutes REAL NOT NULL DEFAULT 0
);
CREATE TABLE overtime_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    ot_type VARCHAR(16) NOT NULL,
    approved_minutes REAL NOT NULL DEFAULT 0,
    rate REAL,
    status VARCHAR(16) NOT NULL DEFAULT 'CONFIRMED'
);
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(100) NOT NULL,
    work_time_system_id INTEGER
);
CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    ot_rates TEXT
);
CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME
);
CREATE TABLE piece_rate_warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    batch_id INTEGER,
    employee_id INTEGER,
    work_date DATE,
    code VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'WARN',
    actual_value REAL,
    threshold_value REAL,
    detail_json TEXT,
    created_at DATETIME
);
"""

TENANT = 1


@pytest.fixture()
def conn():
    connection = _p2_mem_conn()
    connection.executescript(_SCHEMA)
    yield connection
    connection.close()


def _payload(**overrides):
    payload = {
        'employee_id': 1001,
        'work_date': '2026-12-05',
        'source_type': 'WORK_REPORT',
        'origin_key': 'MES:work_order:9:1',
        'good_qty': 12.5,
        'defect_qty': 0.5,
        'unit_price': 3.33333,
        'minutes': 60,
    }
    payload.update(overrides)
    return payload


def _count(conn):
    return conn.execute('SELECT COUNT(*) FROM piece_rate_records').fetchone()[0]


# ---------------------------------------------------------------------------
# 1 金额计算
# ---------------------------------------------------------------------------

def test_compute_amount_rounds_half_up_4_places():
    assert compute_amount(12.5, 3.33333) == 41.6666
    assert compute_amount(1, 0.00005) == 0.0001
    assert compute_amount(3, 0.33335) == 1.0001


def test_upsert_ignores_incoming_amount(conn):
    result = upsert_from_source(conn, TENANT, _payload(amount=999.99))
    assert result['amount'] == 41.6666
    row = conn.execute(
        'SELECT amount FROM piece_rate_records WHERE id=?', (result['record_id'],)).fetchone()
    assert row[0] == 41.6666


def test_upsert_requires_unit_price(conn):
    with pytest.raises(ValueError, match='PIECE_UNIT_PRICE_REQUIRED'):
        upsert_from_source(conn, TENANT, _payload(unit_price=None))


# ---------------------------------------------------------------------------
# 2 幂等：同 origin_key 只更新
# ---------------------------------------------------------------------------

def test_same_origin_key_updates_without_insert(conn):
    first = upsert_from_source(conn, TENANT, _payload())
    second = upsert_from_source(conn, TENANT, _payload(good_qty=10, unit_price=2))
    assert first['record_id'] == second['record_id']
    assert second['created'] is False
    assert _count(conn) == 1
    row = conn.execute(
        'SELECT good_qty, unit_price, amount, status FROM piece_rate_records '
        'WHERE id=?', (first['record_id'],)).fetchone()
    assert row[0] == 10 and row[1] == 2 and row[2] == 20 and row[3] == STATUS_DRAFT


def test_manual_source_generates_origin_key(conn):
    result = upsert_from_source(conn, TENANT, _payload(source_type='MANUAL', origin_key=None))
    key = conn.execute(
        'SELECT origin_key FROM piece_rate_records WHERE id=?', (result['record_id'],)).fetchone()[0]
    assert key.startswith('manual:')


def test_create_hook_fills_origin_key_and_amount():
    data = derive_on_create_hook(
        None, {'good_qty': 12.5, 'unit_price': 3.2, 'amount': 999})
    assert data['origin_key'].startswith('manual:')
    assert data['amount'] == 40.0


def test_create_hook_keeps_provided_origin_key():
    data = derive_on_create_hook(
        None, {'good_qty': 1, 'unit_price': 1, 'origin_key': 'mes:wo:1:1'})
    assert data['origin_key'] == 'mes:wo:1:1'


def test_create_hook_leaves_amount_on_bad_numeric():
    data = derive_on_create_hook(None, {'good_qty': 'abc', 'unit_price': 2,
                                        'amount': 5})
    assert data['amount'] == 5


def test_minutes_prefers_time_entry_snapshot(conn):
    conn.execute('INSERT INTO time_entries (id, tenant_id, minutes) VALUES (77, ?, 95)', (TENANT,))
    result = upsert_from_source(conn, TENANT, _payload(time_entry_id=77, minutes=10))
    row = conn.execute(
        'SELECT minutes FROM piece_rate_records WHERE id=?', (result['record_id'],)).fetchone()
    assert row[0] == 95


# ---------------------------------------------------------------------------
# 3 确认 / 只读
# ---------------------------------------------------------------------------

def test_confirm_then_push_is_readonly(conn):
    record = upsert_from_source(conn, TENANT, _payload())
    confirm_records(conn, TENANT, [record['record_id']])
    status = conn.execute(
        'SELECT status FROM piece_rate_records WHERE id=?', (record['record_id'],)).fetchone()[0]
    assert status == STATUS_CONFIRMED
    with pytest.raises(ValueError, match='PIECE_RECORD_CONFIRMED_READONLY'):
        upsert_from_source(conn, TENANT, _payload(good_qty=1))


def test_confirm_requires_draft(conn):
    record = upsert_from_source(conn, TENANT, _payload())
    confirm_records(conn, TENANT, [record['record_id']])
    with pytest.raises(ValueError, match='PIECE_RECORD_NOT_DRAFT'):
        confirm_records(conn, TENANT, [record['record_id']])


def test_confirm_missing_record(conn):
    with pytest.raises(ValueError, match='PIECE_RECORD_NOT_FOUND'):
        confirm_records(conn, TENANT, [123456])


# ---------------------------------------------------------------------------
# 4-6 冲正
# ---------------------------------------------------------------------------

def _confirmed_id(conn):
    record = upsert_from_source(conn, TENANT, _payload())
    confirm_records(conn, TENANT, [record['record_id']])
    return record['record_id']


def test_reverse_creates_negative_confirmed_row(conn):
    original_id = _confirmed_id(conn)
    result = reverse_record(conn, TENANT, original_id, 'MES 重复推送')

    assert result['new_status'] == STATUS_REVERSED
    original = conn.execute(
        'SELECT status FROM piece_rate_records WHERE id=?', (original_id,)).fetchone()
    assert original[0] == STATUS_REVERSED

    reversal = conn.execute(
        'SELECT good_qty, amount, status, reversal_of_id, origin_key '
        'FROM piece_rate_records WHERE id=?', (result['reversal_id'],)).fetchone()
    assert reversal[0] == -12.5
    assert reversal[1] == -41.6666
    assert reversal[2] == STATUS_CONFIRMED
    assert reversal[3] == original_id
    assert reversal[4] == 'reversal:%s' % original_id

    # 原记录只读：推送与确认都被拒
    with pytest.raises(ValueError, match='PIECE_RECORD_REVERSED_READONLY'):
        upsert_from_source(conn, TENANT, _payload(good_qty=1))
    with pytest.raises(ValueError, match='PIECE_RECORD_NOT_DRAFT'):
        confirm_records(conn, TENANT, [original_id])


def test_reverse_requires_reason(conn):
    original_id = _confirmed_id(conn)
    with pytest.raises(ValueError, match='PIECE_REVERSE_REASON_REQUIRED'):
        reverse_record(conn, TENANT, original_id, '  ')


def test_reverse_twice_rejected(conn):
    original_id = _confirmed_id(conn)
    reverse_record(conn, TENANT, original_id, '第一次冲正')
    with pytest.raises(ValueError, match='PIECE_RECORD_ALREADY_REVERSED'):
        reverse_record(conn, TENANT, original_id, '第二次冲正')


def test_reverse_of_reversal_rejected(conn):
    original_id = _confirmed_id(conn)
    reversal_id = reverse_record(conn, TENANT, original_id, '冲正')['reversal_id']
    with pytest.raises(ValueError, match='PIECE_REVERSAL_OF_REVERSAL'):
        reverse_record(conn, TENANT, reversal_id, '对负数行再冲正')


def test_reverse_draft_record_rejected(conn):
    record = upsert_from_source(conn, TENANT, _payload())
    with pytest.raises(ValueError, match='PIECE_RECORD_NOT_CONFIRMED'):
        reverse_record(conn, TENANT, record['record_id'], '未确认不可冲正')


def test_reverse_blocked_when_batch_exported(conn):
    original_id = _confirmed_id(conn)
    conn.execute(
        "INSERT INTO attendance_payroll_inputs (id, tenant_id, status, period_start, period_end) "
        "VALUES (5, ?, 'EXPORTED', '2026-12-01', '2026-12-31')", (TENANT,))
    conn.execute(
        'INSERT INTO attendance_payroll_input_lines '
        '(tenant_id, batch_id, employee_id, item_code, quantity, unit, amount, source_type, source_id) '
        "VALUES (?, 5, 1001, ?, 12.5, 'PIECE', 41.6666, 'PIECE_RECORD', ?)",
        (TENANT, ITEM_PIECE_RATE_AMOUNT, original_id))
    with pytest.raises(ValueError, match='PIECE_RECORD_LOCKED'):
        reverse_record(conn, TENANT, original_id, '已导出')
    # 锁定拒绝后原记录状态不变
    status = conn.execute(
        'SELECT status FROM piece_rate_records WHERE id=?', (original_id,)).fetchone()[0]
    assert status == STATUS_CONFIRMED


# ---------------------------------------------------------------------------
# 7-9 期间计件工资率
# ---------------------------------------------------------------------------

def test_compute_piece_rate_period(conn):
    for day, qty, minutes in (('2026-12-01', 100, 4800), ('2026-12-02', 100, 4800)):
        record = upsert_from_source(
            conn, TENANT, _payload(work_date=day, good_qty=qty, unit_price=40,
                                   minutes=minutes, origin_key='MES:%s' % day))
        confirm_records(conn, TENANT, [record['record_id']])

    result = compute_piece_rate(conn, TENANT, 1001, '2026-12-01', '2026-12-31')
    assert result['amount_total'] == 8000.0
    assert result['minutes_total'] == 9600
    assert result['rate'] == 50.0
    # rate 不落库：表结构无 rate 列
    columns = {row[1] for row in conn.execute('PRAGMA table_info(piece_rate_records)')}
    assert 'rate' not in columns


def test_compute_piece_rate_without_minutes_rejected(conn):
    record = upsert_from_source(conn, TENANT, _payload(minutes=None))
    confirm_records(conn, TENANT, [record['record_id']])
    with pytest.raises(ValueError, match='PIECE_OT_RATE_UNAVAILABLE'):
        compute_piece_rate(conn, TENANT, 1001, '2026-12-01', '2026-12-31')


# ---------------------------------------------------------------------------
# 8b 最低工资预警（阈值唯一源 = 控制参数 attendance_piece_min_hourly_wage）
# ---------------------------------------------------------------------------

def _stub_param(monkeypatch, raw):
    """替换 read_parameter：只验阈值三态，不依赖真实平台库。"""
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: raw)


def _seed_rate_records(conn, unit_price=40, employee_id=1001):
    """两天 × 100 件 × 4800 分钟 → 4800 元 / 160 小时。"""
    for day in ('2026-12-01', '2026-12-02'):
        record = upsert_from_source(
            conn, TENANT,
            _payload(employee_id=employee_id, work_date=day, good_qty=100,
                     unit_price=unit_price, minutes=4800,
                     origin_key='MES:%s:%s' % (employee_id, day)))
        confirm_records(conn, TENANT, [record['record_id']])


def test_compute_piece_rate_below_min_wage_hit(conn, monkeypatch):
    _seed_rate_records(conn)
    _stub_param(monkeypatch, '60')
    result = compute_piece_rate(conn, TENANT, 1001, '2026-12-01', '2026-12-31',
                                ds=object())
    assert result['rate'] == 50.0
    assert result['min_hourly_wage'] == 60.0
    assert result['below_min_wage'] is True
    assert result['warning_code'] == 'PIECE_RATE_BELOW_MIN_WAGE'


@pytest.mark.parametrize('raw', [None, '0', '0.00', '', 'abc'])
def test_compute_piece_rate_min_wage_not_configured(conn, monkeypatch, raw):
    """缺失 / ≤0 / 非数值 → 阈值不可用，不预警（禁止代码常量）。"""
    _seed_rate_records(conn)
    _stub_param(monkeypatch, raw)
    result = compute_piece_rate(conn, TENANT, 1001, '2026-12-01', '2026-12-31',
                                ds=object())
    assert result['min_hourly_wage'] is None
    assert result['below_min_wage'] is False
    assert result['warning_code'] is None


def test_compute_piece_rate_at_threshold_not_warned(conn, monkeypatch):
    """边界：等于阈值不算低于。"""
    _seed_rate_records(conn)
    _stub_param(monkeypatch, '50')
    result = compute_piece_rate(conn, TENANT, 1001, '2026-12-01', '2026-12-31',
                                ds=object())
    assert result['below_min_wage'] is False


def test_list_piece_rate_warnings_scoped(conn, monkeypatch):
    _seed_rate_records(conn, unit_price=40, employee_id=1001)
    _seed_rate_records(conn, unit_price=80, employee_id=1002)
    _stub_param(monkeypatch, '60')

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                       ds=object())
    assert [w['employee_id'] for w in warnings] == [1001]
    assert warnings[0]['code'] == 'PIECE_RATE_BELOW_MIN_WAGE'
    assert warnings[0]['severity'] == 'WARN'
    assert warnings[0]['actual_value'] == 50.0
    assert warnings[0]['threshold_value'] == 60.0
    assert warnings[0]['detail']['minutes_total'] == 9600

    assert list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                    [1002], ds=object()) == []
    assert list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                    [], ds=object()) == []


def test_compute_overtime_amount_uses_rate_and_factor(conn):
    assert compute_overtime_amount(50, 600, 'WEEKDAY') == 750.0
    assert compute_overtime_amount(50, 60, 'REST_DAY') == 100.0
    assert compute_overtime_amount(50, 60, 'HOLIDAY') == 150.0


# ---------------------------------------------------------------------------
# 10 导出行 DTO
# ---------------------------------------------------------------------------

def test_build_piece_rate_lines_aggregates_and_nets(conn):
    first = upsert_from_source(conn, TENANT, _payload(work_date='2026-12-03'))
    second = upsert_from_source(
        conn, TENANT, _payload(work_date='2026-12-04', good_qty=7.5, origin_key='MES:2'))
    confirm_records(conn, TENANT, [first['record_id'], second['record_id']])
    reverse_record(conn, TENANT, second['record_id'], '重复报工')

    lines = build_piece_rate_lines(conn, TENANT, 1, '2026-12-01', '2026-12-31')
    assert len(lines) == 1
    line = lines[0]
    assert line['item_code'] == ITEM_PIECE_RATE_AMOUNT
    assert line['unit'] == 'PIECE'
    assert line['source_type'] == 'PIECE_RECORD'
    assert line['quantity'] == 12.5
    # 浮点求和允许末位误差，按 4 位口径比对
    assert round(line['amount'], 4) == 41.6666
    assert line['source_id'] == first['record_id']


def test_build_piece_rate_lines_empty_when_no_confirmed(conn):
    upsert_from_source(conn, TENANT, _payload())
    assert build_piece_rate_lines(conn, TENANT, 1, '2026-12-01', '2026-12-31') == []


# ---------------------------------------------------------------------------
# 12 工序实例报工上限（T6：确认期拦截，读 work_order_operations.qty_confirmed）
# ---------------------------------------------------------------------------

def _seed_operation(conn, planned_qty=100, qty_per=1, qty_confirmed=0,
                    operation_id=501, definition_operation_id=77):
    """工单 planned_qty × 工序 qty_per → 应完成量；工序上带已确认量。"""
    conn.execute(
        'INSERT INTO work_orders (id, tenant_id, work_order_no, planned_qty) '
        'VALUES (900, ?, ?, ?)',
        (TENANT, 'WO-900', planned_qty))
    conn.execute(
        'INSERT INTO work_order_operations '
        '(id, tenant_id, work_order_id, seq, operation_name, qty_confirmed, '
        ' work_definition_operation_id) VALUES (?, ?, 900, 10, ?, ?, ?)',
        (operation_id, TENANT, '车削', qty_confirmed, definition_operation_id))
    if definition_operation_id is not None:
        conn.execute(
            'INSERT INTO work_definition_operations '
            '(id, tenant_id, definition_id, seq, operation_name, qty_per) '
            'VALUES (?, ?, 1, 10, ?, ?)',
            (definition_operation_id, TENANT, '车削', qty_per))


def test_qty_limit_equal_passes_on_confirm(conn):
    _seed_operation(conn, planned_qty=100, qty_confirmed=90)
    record = upsert_from_source(
        conn, TENANT, _payload(good_qty=10, work_order_operation_id=501))
    assert confirm_records(conn, TENANT, [record['record_id']])['confirmed_count'] == 1


def test_qty_limit_exceeded_blocks_confirm(conn):
    _seed_operation(conn, planned_qty=100, qty_confirmed=90)
    record = upsert_from_source(
        conn, TENANT, _payload(good_qty=11, work_order_operation_id=501))
    with pytest.raises(PieceQtyLimitError) as excinfo:
        confirm_records(conn, TENANT, [record['record_id']])
    assert str(excinfo.value) == 'PIECE_QTY_EXCEEDS_ASSIGNED'
    assert excinfo.value.receipt == {
        'assigned_qty': 100.0, 'used_qty': 90.0, 'incoming_qty': 11.0}
    status = conn.execute(
        'SELECT status FROM piece_rate_records WHERE id=?',
        (record['record_id'],)).fetchone()[0]
    assert status == STATUS_DRAFT


def test_qty_limit_scales_by_qty_per(conn):
    """应完成量 = planned_qty × qty_per（100 × 2 = 200）。"""
    _seed_operation(conn, planned_qty=100, qty_per=2, qty_confirmed=150)
    ok = upsert_from_source(
        conn, TENANT, _payload(good_qty=50, work_order_operation_id=501,
                               origin_key='MES:ok'))
    assert confirm_records(conn, TENANT, [ok['record_id']])['confirmed_count'] == 1
    over = upsert_from_source(
        conn, TENANT, _payload(good_qty=51, work_order_operation_id=501,
                               origin_key='MES:over'))
    with pytest.raises(PieceQtyLimitError):
        confirm_records(conn, TENANT, [over['record_id']])


def test_qty_limit_skipped_without_operation(conn):
    record = upsert_from_source(conn, TENANT, _payload(good_qty=9999))
    assert confirm_records(conn, TENANT, [record['record_id']])['confirmed_count'] == 1


def test_qty_limit_skipped_without_planned_qty(conn):
    """工单计划量为空 → 不设上限，不误伤。"""
    _seed_operation(conn, planned_qty=None, qty_confirmed=0)
    record = upsert_from_source(
        conn, TENANT, _payload(good_qty=9999, work_order_operation_id=501))
    assert confirm_records(conn, TENANT, [record['record_id']])['confirmed_count'] == 1


# ---------------------------------------------------------------------------
# 13 工序偏差预警（Σ 计件净产量 vs qty_confirmed）
# ---------------------------------------------------------------------------

def test_operation_qty_mismatch_warning(conn, monkeypatch):
    _seed_operation(conn, planned_qty=100, qty_confirmed=0)
    _stub_param(monkeypatch, None)
    record = upsert_from_source(
        conn, TENANT, _payload(good_qty=40, work_order_operation_id=501))
    confirm_records(conn, TENANT, [record['record_id']])

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                        ds=object())
    mismatch = [w for w in warnings if w['code'] == 'PIECE_QTY_MISMATCH_OPERATION']
    assert len(mismatch) == 1
    assert mismatch[0]['employee_id'] is None
    assert mismatch[0]['severity'] == 'WARN'
    assert mismatch[0]['actual_value'] == 40.0
    assert mismatch[0]['threshold_value'] == 0.0
    assert mismatch[0]['detail']['work_order_operation_id'] == 501
    assert mismatch[0]['detail']['work_order_id'] == 900
    assert mismatch[0]['detail']['operation_name'] == '车削'

    # 4 位小数容差内不预警
    conn.execute('UPDATE work_order_operations SET qty_confirmed = 40.0001 WHERE id = 501')
    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                        ds=object())
    assert [w for w in warnings
            if w['code'] == 'PIECE_QTY_MISMATCH_OPERATION'] == []


# ---------------------------------------------------------------------------
# 14 计件加班加成（T7：UNIT_PRICE_ADJUST，倍率唯一源 ot_rates）
# ---------------------------------------------------------------------------

def _stub_param_map(monkeypatch, mapping):
    """按 code 分派参数值（口径与阈值各取所需）。"""
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: mapping.get(code, default))


def _seed_ot_config(conn, ot_rates=None, employee_id=1001):
    """考勤组 → 工时制度（ot_rates JSON） → 员工归属。"""
    raw = None if ot_rates is None else json.dumps(ot_rates)
    conn.execute('INSERT INTO attendance_work_time_systems '
                 '(id, tenant_id, ot_rates) VALUES (701, ?, ?)', (TENANT, raw))
    conn.execute('INSERT INTO attendance_groups '
                 '(id, tenant_id, name, work_time_system_id) '
                 'VALUES (601, ?, ?, 701)', (TENANT, '计件组'))
    conn.execute('INSERT INTO attendance_group_members '
                 '(tenant_id, group_id, employee_id, effective_from, effective_to) '
                 "VALUES (?, 601, ?, '2026-01-01', NULL)", (TENANT, employee_id))
    conn.execute('INSERT INTO attendance_daily_results '
                 '(tenant_id, employee_id, work_date, worked_minutes) '
                 'VALUES (?, ?, ?, ?)', (TENANT, employee_id, '2026-12-05', 600))


def _seed_ot_day(conn, day='2026-12-05', ot=None, confirm=True,
                 employee_id=1001):
    """当日计件 10 × 10 = 100 元；OT 按类型记 approved_minutes。"""
    for ot_type, minutes in (ot or {}).items():
        conn.execute('INSERT INTO overtime_records '
                     '(tenant_id, employee_id, work_date, ot_type, '
                     ' approved_minutes, status) '
                     "VALUES (?, ?, ?, ?, ?, 'CONFIRMED')",
                     (TENANT, employee_id, day, ot_type, minutes))
    record = upsert_from_source(
        conn, TENANT,
        _payload(employee_id=employee_id, work_date=day, good_qty=10,
                 unit_price=10, minutes=600,
                 origin_key='MES:ot:%s:%s' % (employee_id, day)))
    if confirm:
        confirm_records(conn, TENANT, [record['record_id']])


def test_piece_ot_premium_splits_by_type(conn, monkeypatch):
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    # 倍率键大小写混写、数值字符串 → 归一化后可用
    _seed_ot_config(conn, {'weekday': 1.5, 'REST_DAY': '2'})
    _seed_ot_day(conn, ot={'WEEKDAY': 120, 'REST_DAY': 60})

    result = compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                      '2026-12-31', ds=object())
    assert result['mode'] == 'UNIT_PRICE_ADJUST'
    # 工作日 100 × (120/600) × 0.5 + 休息日 100 × (60/600) × 1.0 = 20.0
    assert result['premium'] == 20.0
    assert {d['ot_type'] for d in result['details']} == {'WEEKDAY', 'REST_DAY'}
    assert piece_minutes_by_employee(conn, TENANT, 1001, '2026-12-01', '2026-12-31') == 600


def test_piece_ot_premium_share_capped_at_one(conn, monkeypatch):
    """加班分钟超过出勤分钟 → 占比截到 1（不放大加成）。"""
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    _seed_ot_config(conn, {'WEEKDAY': 1.5})
    _seed_ot_day(conn, ot={'WEEKDAY': 600})
    result = compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                      '2026-12-31', ds=object())
    assert result['premium'] == 50.0


def test_piece_ot_premium_missing_rate_blocks(conn, monkeypatch):
    """倍率配置缺该加班类型 → block，禁止静默 1.5/2/3。"""
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    _seed_ot_config(conn, {'WEEKDAY': 1.5})
    _seed_ot_day(conn, ot={'HOLIDAY': 60})
    with pytest.raises(ValueError) as excinfo:
        compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                 '2026-12-31', ds=object())
    assert str(excinfo.value) == 'PIECE_OT_RATE_MISSING'


def test_piece_ot_premium_without_worktime_system_blocks(conn, monkeypatch):
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    # 只有出勤事实、没有考勤组成员关系 → 解析不到倍率
    conn.execute('INSERT INTO attendance_daily_results '
                 '(tenant_id, employee_id, work_date, worked_minutes) '
                 "VALUES (?, 1001, '2026-12-05', 600)", (TENANT,))
    _seed_ot_day(conn, ot={'WEEKDAY': 60})
    with pytest.raises(ValueError) as excinfo:
        compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                 '2026-12-31', ds=object())
    assert str(excinfo.value) == 'PIECE_OT_RATE_MISSING'


def test_piece_ot_premium_hourly_rate_mode_skips(conn, monkeypatch):
    """HOURLY_RATE 回滚口径：不生成加成（加班费仍按小时工资口径）。"""
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'HOURLY_RATE'})
    _seed_ot_config(conn, {'WEEKDAY': 1.5})
    _seed_ot_day(conn, ot={'WEEKDAY': 120})
    result = compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                      '2026-12-31', ds=object())
    assert result['mode'] == 'HOURLY_RATE'
    assert result['premium'] == 0.0
    assert result['details'] == []


def test_piece_ot_premium_ignores_draft(conn, monkeypatch):
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    _seed_ot_config(conn, {'WEEKDAY': 1.5})
    _seed_ot_day(conn, ot={'WEEKDAY': 120}, confirm=False)
    result = compute_piece_ot_premium(conn, TENANT, 1001, '2026-12-01',
                                      '2026-12-31', ds=object())
    assert result['premium'] == 0.0


def test_build_piece_ot_premium_lines_dto(conn, monkeypatch):
    _stub_param_map(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    _seed_ot_config(conn, {'WEEKDAY': 1.5})
    _seed_ot_day(conn, ot={'WEEKDAY': 120})
    lines = build_piece_ot_premium_lines(conn, TENANT, '2026-12-01', '2026-12-31',
                                         [1001, 1002], ds=object())
    assert lines == [{
        'employee_id': 1001,
        'item_code': ITEM_PIECE_OT_PREMIUM,
        'quantity': 1.0,
        'unit': 'AMOUNT',
        'amount': 10.0,
        'source_type': 'PIECE_RECORD',
        'source_id': None,
    }]


# ---------------------------------------------------------------------------
# 15 单价规则：匹配优先级 / 期间 / 歧义
# ---------------------------------------------------------------------------

def _seed_rule(conn, **overrides):
    """插入一条 piece_rate_rule，返回 rule_id（字段缺省按"全局 ACTIVE 无阶梯"）。"""
    values = {
        'tenant_id': TENANT,
        'name': '默认规则',
        'work_definition_operation_id': None,
        'item_id': None,
        'process_code': None,
        'base_price': 5,
        'tier_mode': 'NONE',
        'priority': 100,
        'version': 1,
        'effective_from': None,
        'effective_to': None,
        'org_id': None,
        'status': 'ACTIVE',
        'created_at': '2026-01-01 00:00:00',
        'updated_at': '2026-01-01 00:00:00',
    }
    values.update(overrides)
    columns = ', '.join(values)
    marks = ', '.join('?' for _ in values)
    cur = conn.execute(
        'INSERT INTO piece_rate_rules (%s) VALUES (%s)' % (columns, marks),
        tuple(values.values()))
    return int(cur.lastrowid)


def _seed_tier(conn, rule_id, from_qty, factor, sort_order=0):
    conn.execute(
        'INSERT INTO piece_rate_rule_tiers '
        '(tenant_id, rule_id, from_qty, factor, sort_order) VALUES (?, ?, ?, ?, ?)',
        (TENANT, rule_id, from_qty, factor, sort_order))


def test_resolve_unit_price_input_wins(conn):
    _seed_rule(conn, work_definition_operation_id=11, base_price=5)
    result = resolve_unit_price(
        conn, TENANT, {'unit_price': 3.5, 'work_definition_operation_id': 11})
    assert result['unit_price'] == 3.5
    assert result['price_origin'] == 'INPUT'
    assert result['rule_id'] is None
    assert result['rule_snapshot'] == {'source': 'INPUT', 'price': 3.5}

    # 非正数手工单价不合法，且不得回落规则
    with pytest.raises(ValueError, match='PIECE_UNIT_PRICE_REQUIRED'):
        resolve_unit_price(conn, TENANT, {'unit_price': 0, 'work_definition_operation_id': 11})


def test_resolve_unit_price_operation_beats_item(conn):
    operation_rule = _seed_rule(
        conn, name='工序规则', work_definition_operation_id=11, base_price=5)
    _seed_rule(conn, name='物料规则', item_id=5, base_price=7)
    result = resolve_unit_price(conn, TENANT, {
        'work_definition_operation_id': 11, 'item_id': 5,
        'work_date': '2026-12-05', 'good_qty': 10})
    assert result['rule_id'] == operation_rule
    assert result['unit_price'] == 5.0
    assert result['price_origin'] == 'RULE'
    assert result['rule_snapshot']['source'] == 'RULE'
    assert result['rule_snapshot']['rule_version'] == 1
    assert result['rule_snapshot']['candidate_count'] == 2
    assert result['warning_codes'] == []


def test_resolve_unit_price_item_fallback(conn):
    item_rule = _seed_rule(conn, name='物料规则', item_id=5, base_price=7)
    # 记录无工序、只带物料 → 物料规则兜底（match_rank 1）
    result = resolve_unit_price(
        conn, TENANT, {'item_id': 5, 'work_date': '2026-12-05', 'good_qty': 1})
    assert result['rule_id'] == item_rule
    assert result['unit_price'] == 7.0


def test_resolve_unit_price_org_rule_wins(conn):
    _seed_rule(conn, name='全局规则', work_definition_operation_id=11, base_price=5)
    org_rule = _seed_rule(
        conn, name='组织专属', work_definition_operation_id=11, base_price=6, org_id=9)
    result = resolve_unit_price(conn, TENANT, {
        'work_definition_operation_id': 11, 'org_id': 9, 'work_date': '2026-12-05'})
    assert result['rule_id'] == org_rule
    assert result['unit_price'] == 6.0

    # 组织专属规则对无组织记录不命中（ORG_MISMATCH），回落全局规则
    global_rule = conn.execute(
        "SELECT id FROM piece_rate_rules WHERE name = '全局规则'").fetchone()[0]
    fallback = resolve_unit_price(conn, TENANT, {
        'work_definition_operation_id': 11, 'work_date': '2026-12-05'})
    assert fallback['rule_id'] == global_rule


def test_resolve_unit_price_period_not_covered_blocks(conn):
    _seed_rule(conn, work_definition_operation_id=11, base_price=5,
               effective_from='2026-12-10 00:00:00')
    _seed_rule(conn, name='已失效', work_definition_operation_id=11, base_price=6,
               effective_to='2026-11-30 00:00:00')
    with pytest.raises(ValueError, match='PIECE_UNIT_PRICE_REQUIRED'):
        resolve_unit_price(conn, TENANT, {
            'work_definition_operation_id': 11, 'work_date': '2026-12-05'})


def test_resolve_unit_price_draft_rule_blocks(conn):
    _seed_rule(conn, work_definition_operation_id=11, base_price=5, status='DRAFT')
    with pytest.raises(ValueError, match='PIECE_UNIT_PRICE_REQUIRED'):
        resolve_unit_price(conn, TENANT, {
            'work_definition_operation_id': 11, 'work_date': '2026-12-05'})


def test_resolve_unit_price_ambiguous_rule_warns(conn):
    _seed_rule(conn, name='旧规则', work_definition_operation_id=11, base_price=5,
               updated_at='2026-12-01 12:00:00')
    newer = _seed_rule(conn, name='新规则', work_definition_operation_id=11, base_price=6,
                       updated_at='2026-12-02 12:00:00')
    result = resolve_unit_price(conn, TENANT, {
        'work_definition_operation_id': 11, 'work_date': '2026-12-05', 'good_qty': 10})
    # 优先级并列 → 取最近更新，并打歧义预警
    assert result['rule_id'] == newer
    assert WARNING_CODE_RULE_AMBIGUOUS in result['warning_codes']
    assert result['rule_snapshot']['candidate_count'] == 2


def test_explain_price_reports_candidates_and_eliminations(conn):
    active = _seed_rule(conn, name='生效规则', work_definition_operation_id=11, base_price=5)
    _seed_rule(conn, name='草稿规则', work_definition_operation_id=11, base_price=6,
               status='DRAFT')
    _seed_rule(conn, name='超期规则', work_definition_operation_id=11, base_price=7,
               effective_to='2026-11-30 00:00:00')
    result = explain_price(conn, TENANT, {
        'work_definition_operation_id': 11, 'work_date': '2026-12-05', 'good_qty': 10})
    assert result['final']['rule_id'] == active
    assert result['final']['reason'] == 'RULE_MATCHED'
    assert result['final']['unit_price'] == 5.0
    assert [c['rule_id'] for c in result['candidates']] == [active]
    reasons = {item['name']: item['reason'] for item in result['eliminated']}
    assert reasons == {'草稿规则': 'STATUS_NOT_ACTIVE', '超期规则': 'PERIOD_NOT_COVERED'}
    assert result['warning_codes'] == []


def test_explain_price_without_rule_returns_none(conn):
    result = explain_price(conn, TENANT, {
        'work_definition_operation_id': 99, 'work_date': '2026-12-05'})
    assert result['final'] is None
    assert 'PIECE_UNIT_PRICE_REQUIRED' in result['warning_codes']


# ---------------------------------------------------------------------------
# 16 阶梯金额与单价快照
# ---------------------------------------------------------------------------

def test_compute_amount_with_tier_marginal():
    tiers = [{'from_qty': 800, 'factor': 1.2}]
    assert compute_amount_with_tier(1000, 1, tiers) == 1040.0
    assert compute_amount_with_tier(800, 1, tiers) == 800.0
    assert compute_amount_with_tier(500, 1, tiers) == 500.0
    assert compute_amount_with_tier(1000, 1) == 1000.0
    # 多段：≤800 原价、800-1500 ×1.2、1500 以上 ×1.5
    tiers2 = [{'from_qty': 800, 'factor': 1.2}, {'from_qty': 1500, 'factor': 1.5}]
    assert compute_amount_with_tier(2000, 1, tiers2) == 2390.0


def test_upsert_rule_marginal_snapshot_and_amount(conn):
    rule_id = _seed_rule(conn, work_definition_operation_id=11, base_price=1,
                         tier_mode='MARGINAL', version=3,
                         effective_from='2026-12-01 00:00:00',
                         effective_to='2026-12-31 23:59:59')
    _seed_tier(conn, rule_id, 800, 1.2)
    result = upsert_from_source(conn, TENANT, _payload(
        unit_price=None, good_qty=1000, work_definition_operation_id=11))
    assert result['amount'] == 1040.0
    assert result['price_origin'] == 'RULE'
    assert result['rule_id'] == rule_id

    row = conn.execute(
        'SELECT unit_price, rule_version, price_origin, rule_snapshot_json '
        'FROM piece_rate_records WHERE id=?', (result['record_id'],)).fetchone()
    assert row[0] == 1.0
    assert row[1] == 3
    assert row[2] == 'RULE'
    snapshot = json.loads(row[3])
    assert snapshot['source'] == 'RULE'
    assert snapshot['tier_mode'] == 'MARGINAL'
    assert snapshot['tiers'] == [{'from_qty': 800.0, 'factor': 1.2, 'sort_order': 0}]
    assert snapshot['factor'] == 1.2


def test_upsert_input_price_writes_input_snapshot(conn):
    result = upsert_from_source(conn, TENANT, _payload(unit_price=2.5, good_qty=4))
    assert result['price_origin'] == 'INPUT'
    assert result['rule_id'] is None
    snapshot = json.loads(conn.execute(
        'SELECT rule_snapshot_json FROM piece_rate_records WHERE id=?',
        (result['record_id'],)).fetchone()[0])
    assert snapshot == {'source': 'INPUT', 'price': 2.5}


def test_confirm_keeps_rule_tier_amount_after_rule_change(conn):
    rule_id = _seed_rule(conn, work_definition_operation_id=11, base_price=1,
                         tier_mode='MARGINAL')
    _seed_tier(conn, rule_id, 800, 1.2)
    record = upsert_from_source(conn, TENANT, _payload(
        unit_price=None, good_qty=1000, work_definition_operation_id=11))
    assert record['amount'] == 1040.0

    # 规则改价不回溯已生成记录：确认期按快照重算仍是 1040
    conn.execute('UPDATE piece_rate_rules SET base_price = 5 WHERE id = ?', (rule_id,))
    confirm_records(conn, TENANT, [record['record_id']])
    amount = conn.execute(
        'SELECT amount FROM piece_rate_records WHERE id=?',
        (record['record_id'],)).fetchone()[0]
    assert amount == 1040.0


def test_reverse_copies_price_snapshot(conn):
    rule_id = _seed_rule(conn, work_definition_operation_id=11, base_price=1,
                         tier_mode='MARGINAL')
    _seed_tier(conn, rule_id, 800, 1.2)
    record = upsert_from_source(conn, TENANT, _payload(
        unit_price=None, good_qty=1000, work_definition_operation_id=11))
    confirm_records(conn, TENANT, [record['record_id']])
    result = reverse_record(conn, TENANT, record['record_id'], '返工')
    row = conn.execute(
        'SELECT rule_id, rule_version, price_origin, rule_snapshot_json, amount '
        'FROM piece_rate_records WHERE id=?', (result['reversal_id'],)).fetchone()
    assert row[0] == rule_id
    assert row[1] == 1
    assert row[2] == 'RULE'
    assert json.loads(row[3])['source'] == 'RULE'
    assert row[4] == -1040.0


# ---------------------------------------------------------------------------
# 17 跨期补发（retro_of_id）+ 期间锁回归
# ---------------------------------------------------------------------------

def _make_confirmed(conn, **overrides):
    record = upsert_from_source(conn, TENANT, _payload(**overrides))
    confirm_records(conn, TENANT, [record['record_id']])
    return record


def test_retro_upsert_writes_two_rows_in_new_period(conn):
    original = _make_confirmed(conn, good_qty=10, unit_price=2)
    result = retro_upsert(conn, TENANT, original['record_id'], {
        'work_date': '2026-12-20', 'good_qty': 12, 'unit_price': 2})
    assert result['created'] is True
    assert result['net_qty'] == 2.0
    assert result['net_amount'] == 4.0

    rows = conn.execute(
        'SELECT origin_key, good_qty, unit_price, amount, status, source_type, '
        'work_date, rule_snapshot_json FROM piece_rate_records '
        'WHERE retro_of_id = ? ORDER BY id', (original['record_id'],)).fetchall()
    assert [row[0] for row in rows] == [
        'retro:%d:1' % original['record_id'], 'retro:%d:2' % original['record_id']]
    negative, positive = rows
    assert negative[1] == -10.0 and negative[2] == 2.0 and negative[3] == -20.0
    assert positive[1] == 12.0 and positive[3] == 24.0
    assert [row[4] for row in rows] == [STATUS_CONFIRMED, STATUS_CONFIRMED]
    assert {row[5] for row in rows} == {'RETRO'}
    assert {row[6] for row in rows} == {'2026-12-20'}
    assert json.loads(negative[7]) == {'source': 'INPUT', 'price': 2.0}


def test_retro_upsert_keeps_original_period_untouched(conn):
    original = _make_confirmed(conn, good_qty=10, unit_price=2)
    retro_upsert(conn, TENANT, original['record_id'], {
        'work_date': '2026-12-20', 'good_qty': 12, 'unit_price': 2})
    row = conn.execute(
        'SELECT amount, status, work_date FROM piece_rate_records WHERE id=?',
        (original['record_id'],)).fetchone()
    assert row == (20.0, STATUS_CONFIRMED, '2026-12-05')


def test_retro_upsert_is_idempotent(conn):
    original = _make_confirmed(conn)
    first = retro_upsert(conn, TENANT, original['record_id'],
                         {'work_date': '2026-12-20', 'unit_price': 2})
    second = retro_upsert(conn, TENANT, original['record_id'],
                          {'work_date': '2026-12-20', 'unit_price': 2})
    assert first['reversal_record_id'] == second['reversal_record_id']
    assert first['adjust_record_id'] == second['adjust_record_id']
    assert second['created'] is False
    assert _count(conn) == 3


def test_retro_upsert_guards(conn):
    draft = upsert_from_source(conn, TENANT, _payload())
    with pytest.raises(ValueError, match='PIECE_RETRO_OF_NOT_CONFIRMED'):
        retro_upsert(conn, TENANT, draft['record_id'], {'work_date': '2026-12-20'})
    with pytest.raises(ValueError, match='PIECE_RECORD_NOT_FOUND'):
        retro_upsert(conn, TENANT, 9999, {'work_date': '2026-12-20'})

    original = _make_confirmed(conn)
    with pytest.raises(ValueError, match='PIECE_WORK_DATE_REQUIRED'):
        retro_upsert(conn, TENANT, original['record_id'], {})
    with pytest.raises(ValueError, match='PIECE_GOOD_QTY_INVALID'):
        retro_upsert(conn, TENANT, original['record_id'],
                     {'work_date': '2026-12-20', 'good_qty': -1, 'unit_price': 2})
    # 手工价记录补发不静默沿用原价，必须显式给价或命中规则
    with pytest.raises(ValueError, match='PIECE_UNIT_PRICE_REQUIRED'):
        retro_upsert(conn, TENANT, original['record_id'], {'work_date': '2026-12-20'})


def test_retro_upsert_reprices_with_new_period_rule(conn):
    _seed_rule(conn, name='旧价', work_definition_operation_id=11, base_price=2,
               effective_from='2026-12-01 00:00:00',
               effective_to='2026-12-10 23:59:59')
    original = upsert_from_source(conn, TENANT, _payload(
        unit_price=None, good_qty=10, work_definition_operation_id=11))
    confirm_records(conn, TENANT, [original['record_id']])
    assert original['unit_price'] == 2.0
    # 记录侧只留工序实例关联 → 补发按工序实例反查回工序定义
    conn.execute(
        'INSERT INTO work_order_operations '
        '(id, tenant_id, work_order_id, seq, operation_name, qty_confirmed, '
        ' work_definition_operation_id) '
        "VALUES (21, ?, 9, 1, '组装', 0, 11)", (TENANT,))
    conn.execute(
        'UPDATE piece_rate_records SET work_order_operation_id = 21 WHERE id = ?',
        (original['record_id'],))

    _seed_rule(conn, name='新价', work_definition_operation_id=11, base_price=3,
               effective_from='2026-12-15 00:00:00')
    result = retro_upsert(conn, TENANT, original['record_id'], {
        'work_date': '2026-12-20', 'good_qty': 10})
    assert result['net_amount'] == 10.0  # 30 - 20
    row = conn.execute(
        'SELECT unit_price, amount, price_origin FROM piece_rate_records WHERE id=?',
        (result['adjust_record_id'],)).fetchone()
    assert row == (3.0, 30.0, 'RULE')


def test_retro_lines_export_as_piece_rate_retro(conn):
    original = _make_confirmed(conn, good_qty=10, unit_price=2)
    retro_upsert(conn, TENANT, original['record_id'], {
        'work_date': '2026-12-20', 'unit_price': 2, 'good_qty': 12})

    first = build_piece_rate_lines(conn, TENANT, 1, '2026-12-01', '2026-12-10')
    assert [(line['item_code'], line['amount']) for line in first] == [
        (ITEM_PIECE_RATE_AMOUNT, 20.0)]
    second = build_piece_rate_lines(conn, TENANT, 1, '2026-12-15', '2026-12-31')
    assert [(line['item_code'], line['amount'], line['quantity']) for line in second] == [
        (ITEM_PIECE_RATE_RETRO, 4.0, 2.0)]


def test_exported_period_reverse_blocked_but_retro_allowed(conn):
    original = _make_confirmed(conn, good_qty=10, unit_price=2)
    conn.execute(
        'INSERT INTO attendance_payroll_inputs '
        '(id, tenant_id, status, period_start, period_end) '
        "VALUES (9, ?, 'EXPORTED', '2026-12-01', '2026-12-10')", (TENANT,))
    conn.execute(
        'INSERT INTO attendance_payroll_input_lines '
        '(tenant_id, batch_id, employee_id, item_code, quantity, unit, amount, '
        ' source_type, source_id) '
        "VALUES (?, 9, 1001, 'ATT_PIECE_RATE_AMOUNT', 10, 'PIECE', 20, "
        "'PIECE_RECORD', ?)", (TENANT, original['record_id']))
    with pytest.raises(ValueError, match='PIECE_RECORD_LOCKED'):
        reverse_record(conn, TENANT, original['record_id'], '跨期差错')

    # 期间锁只挡"改历史"，补发走新期间两行 → 允许
    result = retro_upsert(conn, TENANT, original['record_id'], {
        'work_date': '2026-12-20', 'unit_price': 2, 'good_qty': 12})
    assert result['created'] is True


# ---------------------------------------------------------------------------
# 18 稽核码（T10：产量突增 / 重复工序 / 规则歧义 + 批次快照落库）
# ---------------------------------------------------------------------------

def _seed_confirmed(conn, employee_id=1001, work_date='2026-12-05', good_qty=10,
                    item_id=None, process_code=None, origin_key=None,
                    work_order_operation_id=None):
    """直接落一条 CONFIRMED 记录（绕开 upsert，便于构造多日 / 重复工序场景）。"""
    conn.execute(
        'INSERT INTO piece_rate_records '
        '(tenant_id, employee_id, work_date, item_id, process_code, '
        ' work_order_operation_id, source_type, origin_key, good_qty, unit_price, '
        ' amount, status, price_origin) '
        "VALUES (?, ?, ?, ?, ?, ?, 'WORK_REPORT', ?, ?, 1, ?, 'CONFIRMED', 'INPUT')",
        (TENANT, employee_id, work_date, item_id, process_code,
         work_order_operation_id,
         origin_key or 'seed:%s:%s' % (employee_id, work_date),
         good_qty, float(good_qty)),
    )


def test_list_warnings_detects_qty_spike(conn, monkeypatch):
    _stub_param_map(monkeypatch, {
        'attendance_piece_spike_factor': 3,
        'attendance_piece_spike_min_qty': 20,
        'attendance_piece_spike_window_days': 5,
    })
    for day in ('2026-11-25', '2026-11-26', '2026-11-27', '2026-11-28', '2026-11-29'):
        _seed_confirmed(conn, work_date=day, good_qty=6)
    _seed_confirmed(conn, work_date='2026-11-30', good_qty=30)

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-11-30', '2026-11-30',
                                        ds=object())
    spikes = [w for w in warnings if w['code'] == 'PIECE_QTY_SPIKE']
    assert len(spikes) == 1
    spike = spikes[0]
    assert spike['employee_id'] == 1001
    assert spike['work_date'] == '2026-11-30'
    assert spike['actual_value'] == 30.0
    assert spike['threshold_value'] == 18.0  # 前 5 日均值 6 × 3
    assert spike['detail']['baseline_daily_qty'] == 6.0
    assert spike['detail']['window_days'] == 5

    # 参数缺失 → 不预警（禁止代码兜底常量）
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: None)
    assert [w for w in list_piece_rate_warnings(
        conn, TENANT, '2026-11-30', '2026-11-30', ds=object())
        if w['code'] == 'PIECE_QTY_SPIKE'] == []


def test_list_warnings_detects_duplicate_process(conn):
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=10, item_id=77,
                    process_code='OP10', origin_key='mes:1')
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=8, item_id=77,
                    process_code='OP10', origin_key='manual:2')
    # 工序不同 → 不算重复
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=5, item_id=77,
                    process_code='OP20', origin_key='mes:3')

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                        ds=object())
    duplicates = [w for w in warnings if w['code'] == 'PIECE_DUP_PROCESS']
    assert len(duplicates) == 1
    duplicate = duplicates[0]
    assert duplicate['employee_id'] == 1001
    assert duplicate['work_date'] == '2026-12-05'
    assert duplicate['actual_value'] == 2.0
    assert sorted(duplicate['detail']['origin_keys']) == ['manual:2', 'mes:1']
    assert duplicate['detail']['process_code'] == 'OP10'


def test_list_warnings_detects_rule_ambiguity(conn):
    _seed_rule(conn, name='规则A', work_definition_operation_id=11, base_price=5,
               updated_at='2026-12-01 12:00:00')
    _seed_rule(conn, name='规则B', work_definition_operation_id=11, base_price=6,
               updated_at='2026-12-02 12:00:00')
    conn.execute(
        'INSERT INTO work_order_operations '
        '(id, tenant_id, work_order_id, seq, operation_name, qty_confirmed, '
        ' work_definition_operation_id) '
        "VALUES (21, ?, 9, 1, '组装', 0, 11)", (TENANT,))
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=10,
                    work_order_operation_id=21, origin_key='mes:amb')

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                        ds=object())
    ambiguous = [w for w in warnings if w['code'] == 'PIECE_RULE_AMBIGUOUS']
    assert len(ambiguous) == 1
    assert ambiguous[0]['actual_value'] == 2.0
    assert len(ambiguous[0]['detail']['candidate_rule_ids']) == 2
    assert ambiguous[0]['detail']['origin_key'] == 'mes:amb'


def test_save_piece_rate_warnings_overwrites_by_batch(conn):
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=10, item_id=77,
                    process_code='OP10', origin_key='mes:1')
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=8, item_id=77,
                    process_code='OP10', origin_key='manual:2')
    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-01', '2026-12-31',
                                        ds=object())
    assert warnings
    count = save_piece_rate_warnings(conn, TENANT, 9, '2026-12-01', '2026-12-31',
                                     warnings)
    assert count == len(warnings)
    rows = conn.execute(
        'SELECT code, severity, period_start, period_end, detail_json '
        'FROM piece_rate_warnings WHERE tenant_id = ? AND batch_id = 9',
        (TENANT,)).fetchall()
    assert len(rows) == len(warnings)
    assert {row[0] for row in rows} == {w['code'] for w in warnings}
    assert all(row[1] == 'WARN' for row in rows)
    assert all(row[2] == '2026-12-01' and row[3] == '2026-12-31' for row in rows)
    assert json.loads(rows[0][4])

    # 同批重写全量覆盖，不累积
    save_piece_rate_warnings(conn, TENANT, 9, '2026-12-01', '2026-12-31', [])
    assert conn.execute(
        'SELECT COUNT(*) FROM piece_rate_warnings WHERE batch_id = 9').fetchone()[0] == 0


def test_list_warnings_normal_data_returns_zero(conn, monkeypatch):
    """验收口径：正常产量 / 工序不重复 / 无规则歧义 → 0 条预警。"""
    _stub_param_map(monkeypatch, {
        'attendance_piece_spike_factor': 3,
        'attendance_piece_spike_min_qty': 20,
        'attendance_piece_spike_window_days': 5,
    })
    _seed_confirmed(conn, work_date='2026-12-04', good_qty=8, item_id=77,
                    process_code='OP10', origin_key='mes:n1')
    _seed_confirmed(conn, work_date='2026-12-05', good_qty=6, item_id=77,
                    process_code='OP20', origin_key='mes:n2')

    warnings = list_piece_rate_warnings(conn, TENANT, '2026-12-04', '2026-12-05',
                                        ds=object())
    assert warnings == []
    assert save_piece_rate_warnings(conn, TENANT, 9, '2026-12-04', '2026-12-05',
                                    warnings) == 0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
