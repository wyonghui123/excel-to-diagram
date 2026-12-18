# -*- coding: utf-8 -*-
"""履约只读聚合巡检（spec §13.8.2 P6，C1–C24）单元测试。

覆盖:
  · C4 / C6 行级数量与状态自洽
  · C7 / C8 任务引用完整性
  · C9 / C13 服务验收累计（INNER vs LEFT 口径）
  · C10 验收事件流与物化值一致
  · C15 / C16 / C18 / C20 / C21 缺快照 / 缺列 / 未启用时降级 skipped
  · C20 默认 5 分钟容差；C21 默认启用（跨来源时段重叠）
  · C22 / C23 / C24 物料维度（批次断链 / SN 计数 / HU 缓存）

ALLOW_RAW_SQL: 纯内存 sqlite 建表/插数，不触碰应用库；按 conftest raw-SQL
守卫的「文件自身声明放行」约定豁免。
"""
import os
import tempfile
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.fulfillment_reconcile import run
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.receipt_test_doubles import MemDS
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield


def _ds(ddl, statements=()):
    tmpdir = tempfile.mkdtemp(prefix='fulfill_reconcile_')
    conn = _AdapterCompatConnection(
        _tds.make_ds(Path(tmpdir), 'fulfill_reconcile.db'))
    conn.executescript(ddl)
    for sql, params in statements:
        conn.execute(sql, params)
    return MemDS(conn)


def _by_id(report):
    return {item.check_id: item for item in report.checks}


# --------------------------------------------------------------------------
# C4 / C6
# --------------------------------------------------------------------------

LINES_DDL = """
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    qty_requested REAL DEFAULT 0,
    qty_cancelled REAL DEFAULT 0,
    qty_allocated REAL DEFAULT 0,
    qty_fulfilled REAL DEFAULT 0,
    status TEXT,
    superseded_by_line_id INTEGER
);
"""


def test_c4_allocation_drift():
    ds = _ds(LINES_DDL, (
        ('INSERT INTO fulfillment_order_lines VALUES (1,10,0,10,0,?,NULL)',
         ('allocated',)),
        ('INSERT INTO fulfillment_order_lines VALUES (2,10,2,5,0,?,NULL)',
         ('allocated',)),
    ))

    report = run(ds, check_ids=['C4'])

    assert report.failed_checks == ['C4']
    finding = _by_id(report)['C4'].findings[0]
    assert finding['row_id'] == 2
    assert finding['expected'] == 8.0


def test_c4_skips_without_column():
    ds = _ds('CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY);')

    report = run(ds, check_ids=['C4'])

    check = _by_id(report)['C4']
    assert check.status == 'skipped'
    assert 'qty_allocated' in check.note


def test_c6_fulfilled_with_open_qty():
    ds = _ds(LINES_DDL, (
        ('INSERT INTO fulfillment_order_lines VALUES (1,10,0,10,10,?,NULL)',
         ('fulfilled',)),
        ('INSERT INTO fulfillment_order_lines VALUES (2,10,0,10,8,?,NULL)',
         ('fulfilled',)),
    ))

    report = run(ds, check_ids=['C6'])

    check = _by_id(report)['C6']
    assert check.status == 'drift'
    assert [item['row_id'] for item in check.findings] == [2]


# --------------------------------------------------------------------------
# C7 / C8
# --------------------------------------------------------------------------

TASK_DDL = """
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    superseded_by_line_id INTEGER
);
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY,
    doc_ref_type TEXT,
    doc_ref_id TEXT,
    status TEXT
);
"""


def test_c7_missing_line_reference():
    ds = _ds(TASK_DDL, (
        ('INSERT INTO fulfillment_order_lines VALUES (1, NULL)', ()),
        ("INSERT INTO tasks VALUES (1,'fulfillment_order_line','999','open')", ()),
        ("INSERT INTO tasks VALUES (2,'fulfillment_order_line','1','open')", ()),
        ("INSERT INTO tasks VALUES (3,'work_order','999','open')", ()),
    ))

    report = run(ds, check_ids=['C7'])

    check = _by_id(report)['C7']
    assert check.status == 'drift'
    assert [item['task_id'] for item in check.findings] == [1]


def test_c8_active_task_on_superseded_line():
    ds = _ds(TASK_DDL, (
        ('INSERT INTO fulfillment_order_lines VALUES (1, NULL)', ()),
        ('INSERT INTO fulfillment_order_lines VALUES (2, 1)', ()),
        ("INSERT INTO tasks VALUES (1,'fulfillment_order_line','2','open')", ()),
        ("INSERT INTO tasks VALUES (2,'fulfillment_order_line','2','completed')", ()),
    ))

    report = run(ds, check_ids=['C8'])

    check = _by_id(report)['C8']
    assert check.status == 'drift'
    assert [(item['line_id'], item['task_id']) for item in check.findings] == [(2, 1)]


def test_c7_skips_without_tasks_table():
    ds = _ds('CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY);')

    report = run(ds, check_ids=['C7'])

    check = _by_id(report)['C7']
    assert check.status == 'skipped'
    assert 'tasks' in check.note


# --------------------------------------------------------------------------
# C9 / C13
# --------------------------------------------------------------------------

ACCEPT_DDL = """
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    line_id INTEGER,
    accepted_qty REAL DEFAULT 0,
    schedule_kind TEXT,
    status TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    order_line_id INTEGER,
    qty_requested REAL DEFAULT 0,
    qty_cancelled REAL DEFAULT 0,
    status TEXT,
    superseded_by_line_id INTEGER
);
"""

ACCEPT_ROWS = (
    ("INSERT INTO sales_order_schedules VALUES (1,100,5,'service','open')", ()),
    ("INSERT INTO sales_order_schedules VALUES (2,200,3,'service','open')", ()),
    ("INSERT INTO fulfillment_order_lines VALUES (10,100,4,0,'allocated',NULL)", ()),
)


def test_c9_inner_join_flags_over_acceptance():
    report = run(_ds(ACCEPT_DDL, ACCEPT_ROWS), check_ids=['C9'])

    check = _by_id(report)['C9']
    assert check.status == 'drift'
    assert [(item['order_line_id'], item['accepted'], item['expected'])
            for item in check.findings] == [(100, 5.0, 4.0)]


def test_c13_left_join_flags_acceptance_without_fulfillment():
    report = run(_ds(ACCEPT_DDL, ACCEPT_ROWS), check_ids=['C13'])

    check = _by_id(report)['C13']
    assert check.status == 'drift'
    assert [item['order_line_id'] for item in check.findings] == [100, 200]


# --------------------------------------------------------------------------
# C10
# --------------------------------------------------------------------------

EVENT_DDL = """
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    line_id INTEGER,
    accepted_qty REAL DEFAULT 0,
    schedule_kind TEXT,
    status TEXT
);
CREATE TABLE service_events (
    event_type TEXT,
    payload TEXT
);
"""


def test_c10_materialized_vs_event_stream():
    ds = _ds(EVENT_DDL, (
        ("INSERT INTO sales_order_schedules VALUES (1,100,5,'service','open')", ()),
        ("INSERT INTO sales_order_schedules VALUES (2,200,2,'service','open')", ()),
        ("INSERT INTO service_events VALUES ('accept',"
         "'{\"kind\":\"customer_acceptance\",\"schedule_id\":1,\"qty\":3}')", ()),
        ("INSERT INTO service_events VALUES ('accept',"
         "'{\"kind\":\"customer_acceptance\",\"schedule_id\":2,\"qty\":2}')", ()),
    ))

    report = run(ds, check_ids=['C10'])

    check = _by_id(report)['C10']
    assert check.status == 'drift'
    assert [(item['schedule_id'], item['stored'], item['expected'])
            for item in check.findings] == [(1, 5.0, 3.0)]


# --------------------------------------------------------------------------
# 降级 skipped
# --------------------------------------------------------------------------

def test_c15_always_skipped_without_snapshot():
    report = run(_ds('CREATE TABLE dummy (id INTEGER);'), check_ids=['C15'])

    check = _by_id(report)['C15']
    assert check.status == 'skipped'
    assert '历史快照' in check.note


def test_c16_skips_without_billed_qty():
    ds = _ds("""
    CREATE TABLE sales_order_billing_plans (
        id INTEGER PRIMARY KEY, order_line_id INTEGER, acceptance_gate TEXT
    );
    CREATE TABLE sales_order_schedules (
        id INTEGER PRIMARY KEY, line_id INTEGER, accepted_qty REAL,
        schedule_kind TEXT, status TEXT
    );
    """)

    report = run(ds, check_ids=['C16'])

    check = _by_id(report)['C16']
    assert check.status == 'skipped'
    assert 'billed_qty' in check.note


def test_c18_skips_without_detail_table():
    report = run(_ds('CREATE TABLE dummy (id INTEGER);'), check_ids=['C18'])

    check = _by_id(report)['C18']
    assert check.status == 'skipped'
    assert 'external_worker_invoices' in check.note


def test_c20_c21_skip_when_precondition_missing():
    report = run(_ds('CREATE TABLE dummy (id INTEGER);'),
                 check_ids=['C20', 'C21'])

    checks = _by_id(report)
    assert checks['C20'].status == 'skipped'
    assert 'P7' in checks['C20'].note
    assert checks['C21'].status == 'skipped'
    assert '缺少列' in checks['C21'].note, 'C21 默认启用，仅因缺列降级'


# --------------------------------------------------------------------------
# C20 / C21（P7）
# --------------------------------------------------------------------------

TIME_ENTRY_DDL = """
CREATE TABLE time_entries (
    id INTEGER PRIMARY KEY,
    resource_id INTEGER,
    work_date TEXT,
    minutes INTEGER,
    started_at TEXT,
    ended_at TEXT,
    source_system TEXT
);
"""


def test_c20_two_level_reconciliation_tolerance():
    ds = _ds(TIME_ENTRY_DDL + """
    CREATE TABLE hcm_time_summaries (
        resource_id INTEGER, work_date TEXT, approved_minutes INTEGER
    );
    """, (
        ('INSERT INTO hcm_time_summaries VALUES (1, ?, 60)',
         ('2026-12-09',)),
        ('INSERT INTO time_entries (id, resource_id, work_date, minutes) '
         'VALUES (1, 1, ?, 64)', ('2026-12-09',)),
        ('INSERT INTO hcm_time_summaries VALUES (2, ?, 60)',
         ('2026-12-09',)),
        ('INSERT INTO time_entries (id, resource_id, work_date, minutes) '
         'VALUES (2, 2, ?, 66)', ('2026-12-09',)),
    ))

    check = _by_id(run(ds, include_p7=True, check_ids=['C20']))['C20']

    assert check.status == 'drift'
    assert [item['resource_id'] for item in check.findings] == [2], \
        '±5 分钟内不报警，超过才报警'


def test_c21_cross_source_overlap_default_enabled():
    ds = _ds(TIME_ENTRY_DDL, (
        ('INSERT INTO time_entries VALUES '
         "(1, 1, NULL, 120, '2026-12-09 08:00:00', '2026-12-09 10:00:00', 'erp')",
         ()),
        ('INSERT INTO time_entries VALUES '
         "(2, 1, NULL, 120, '2026-12-09 09:00:00', '2026-12-09 11:00:00', 'hcm')",
         ()),
        ('INSERT INTO time_entries VALUES '
         "(3, 1, NULL, 60, '2026-12-09 12:00:00', '2026-12-09 13:00:00', 'erp')",
         ()),
        ('INSERT INTO time_entries VALUES '
         "(4, 1, NULL, 60, '2026-12-09 12:30:00', '2026-12-09 13:30:00', 'erp')",
         ()),
    ))

    check = _by_id(run(ds, check_ids=['C21']))['C21']

    assert check.status == 'drift'
    assert len(check.findings) == 1, '同来源重叠不报警'
    finding = check.findings[0]
    assert (finding['left_entry_id'], finding['right_entry_id']) == (1, 2)


def test_unknown_check_id_raises():
    with pytest.raises(ValueError):
        run(_ds('CREATE TABLE dummy (id INTEGER);'), check_ids=['C99'])


# --------------------------------------------------------------------------
# C22 / C23 / C24（物料维度 §17.6.1）
# --------------------------------------------------------------------------

BATCH_LINES_DDL = """
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY, fulfillment_line_no TEXT, lot_id INTEGER
);
CREATE TABLE batches (id INTEGER PRIMARY KEY);
"""

SERIAL_DDL = """
CREATE TABLE document_serial_links (
    doc_type TEXT, doc_id INTEGER, line_id INTEGER, serial_id INTEGER
);
CREATE TABLE serial_transactions (
    doc_type TEXT, doc_id INTEGER, line_id INTEGER
);
"""

HU_DDL = """
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY, fulfillment_line_no TEXT,
    fulfillment_order_id INTEGER, packing_unit_id INTEGER
);
CREATE TABLE handling_units (id INTEGER PRIMARY KEY);
CREATE TABLE document_hu_link_view (hu_id INTEGER, doc_type TEXT, doc_id INTEGER);
"""


def test_c22_missing_batch_is_drift():
    ds = _ds(BATCH_LINES_DDL, (
        ('INSERT INTO batches VALUES (7)', ()),
        ('INSERT INTO fulfillment_order_lines VALUES (1, ?, 7)', ('FO-1-01',)),
        ('INSERT INTO fulfillment_order_lines VALUES (2, ?, 99)', ('FO-1-02',)),
        ('INSERT INTO fulfillment_order_lines VALUES (3, ?, NULL)', ('FO-1-03',)),
    ))

    check = _by_id(run(ds, check_ids=['C22']))['C22']

    assert check.status == 'drift'
    assert [item['lot_id'] for item in check.findings] == [99], \
        '空批次与可解析批次不报警'


def test_c22_skips_without_lot_column():
    check = _by_id(run(_ds(LINES_DDL), check_ids=['C22']))['C22']

    assert check.status == 'skipped'
    assert 'lot_id' in check.note


def test_c23_link_and_txn_count_mismatch():
    ds = _ds(SERIAL_DDL, (
        ('INSERT INTO document_serial_links VALUES (?,1,10,100)', ('shipment',)),
        ('INSERT INTO document_serial_links VALUES (?,1,10,101)', ('shipment',)),
        ('INSERT INTO serial_transactions VALUES (?,1,10)', ('shipment',)),
        ('INSERT INTO document_serial_links VALUES (?,2,20,200)', ('shipment',)),
        ('INSERT INTO serial_transactions VALUES (?,2,20)', ('shipment',)),
        ('INSERT INTO document_serial_links VALUES (?,5,50,500)', ('receipt',)),
    ))

    check = _by_id(run(ds, check_ids=['C23']))['C23']

    assert check.status == 'drift'
    assert len(check.findings) == 1, '仅已发运维度（shipment）参与对账'
    finding = check.findings[0]
    assert (finding['doc_id'], finding['line_id']) == (1, 10)
    assert (finding['link_count'], finding['txn_count']) == (2, 1)


def test_c24_dangling_and_unlinked_hu():
    ds = _ds(HU_DDL, (
        ('INSERT INTO handling_units VALUES (901)', ()),
        ('INSERT INTO handling_units VALUES (902)', ()),
        ('INSERT INTO fulfillment_order_lines VALUES (1, ?, 50, 900)',
         ('FO-1-01',)),
        ('INSERT INTO fulfillment_order_lines VALUES (2, ?, 50, 901)',
         ('FO-1-02',)),
        ('INSERT INTO fulfillment_order_lines VALUES (3, ?, 50, 902)',
         ('FO-1-03',)),
        ('INSERT INTO fulfillment_order_lines VALUES (4, ?, 50, NULL)',
         ('FO-1-04',)),
        ("INSERT INTO document_hu_link_view VALUES (902, 'fulfillment_order', 50)",
         ()),
    ))

    check = _by_id(run(ds, check_ids=['C24']))['C24']

    assert check.status == 'drift'
    reasons = [(item['line_id'], item['reason']) for item in check.findings]
    assert reasons == [(1, 'hu_not_found'), (2, 'hu_not_linked')]


def test_c24_skips_without_handling_units():
    ds = _ds("""
    CREATE TABLE fulfillment_order_lines (
        id INTEGER PRIMARY KEY, packing_unit_id INTEGER
    );
    """)

    check = _by_id(run(ds, check_ids=['C24']))['C24']

    assert check.status == 'skipped'
    assert 'handling_units' in check.note