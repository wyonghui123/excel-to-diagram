# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v478：开票计划搬迁（S2 复制保留 id / 兼容视图只读 / S3 回滚门槛）。

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md §6.9 / §9.2 T13
"""

import sqlite3

import pytest

from meta.migrations import v478__billing_plan_migration as v478
from meta.tests.shared.schema_subset import create_tables

TABLES = (
    'sales_orders',
    'sales_order_lines',
    'sales_order_schedules',
    'sales_order_billing_plans',
    'customer_invoice_lines',
)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, TABLES)
        conn.execute(
            "INSERT INTO sales_orders (id, order_no, document_type_id, "
            "order_date, customer_account_id, org_id, sales_org_id, "
            "currency_id) VALUES (1, 'SO-0001', 1, '2026-01-01', 100, 1, 1, 1)")
        conn.execute(
            "INSERT INTO sales_order_lines (id, order_id, line_no, "
            "line_type_id, qty, uom_id, net_amount) "
            "VALUES (31, 1, '10', 1, 10, 1, 1000)")
        # 旧表 billing 行：id 故意不连续，验证「id 原样带入 + 序列对齐」
        legacy = (
            (7, 1, 30.0, None, 300.0, 'full', 'planned', '2026-02-01'),
            (42, 2, None, 250.0, 0.0, 'none', 'planned', '2026-03-01'),
            (5, 3, 20.0, None, 100.0, 'partial', 'cancelled', '2026-04-01'),
        )
        for rid, no, pct, fixed, billed, bstatus, status, promised in legacy:
            conn.execute(
                "INSERT INTO sales_order_schedules (id, order_id, line_id, "
                "schedule_no, schedule_kind, promised_date, billing_percent, "
                "billing_fixed_amount, billed_amount, billing_status, status, "
                "tenant_id) VALUES (?, 1, 31, ?, 'billing', ?, ?, ?, ?, ?, ?, 1)",
                (rid, no, promised, pct, fixed, billed, bstatus, status))
        # delivery 行不能搬进开票计划表
        conn.execute(
            "INSERT INTO sales_order_schedules (id, order_id, line_id, "
            "schedule_no, schedule_kind, promised_date, promised_qty, status, "
            "tenant_id) VALUES (50, 1, 31, 1, 'delivery', '2026-02-01', 10, "
            "'planned', 1)")
        # 发票行经 schedule_id 穿透引用旧 billing id（切换后按 id 命中新表）
        for index, schedule_id in enumerate((7, 5), start=1):
            conn.execute(
                "INSERT INTO customer_invoice_lines (id, invoice_id, line_no, "
                "line_type_id, source_doc_type, schedule_id, description, "
                "uom_id, qty, unit_price, tax_code_id, tax_rate_percent) "
                "VALUES (?, 1, ?, 1, 'billing_schedule', ?, 'x', 1, 1, 1, 1, 0)",
                (index, index, schedule_id))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _query(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_copies_rows_preserving_ids_and_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v478.migrate(db_path, skip_backup=True) is True
    # 第二次运行只补缺：已复制行不重复
    assert v478.migrate(db_path, skip_backup=True) is True
    assert v478.verify(db_path) is True

    rows = _query(
        db_path,
        'SELECT id, order_line_id, plan_no, billing_basis, billing_percent, '
        'billing_fixed_amount, billing_amount, due_date, billing_status, '
        'billed_amount FROM sales_order_billing_plans ORDER BY id')
    assert [row[0] for row in rows] == [5, 7, 42]
    by_id = {row[0]: row for row in rows}

    # 比例期次按行净额折算；固定金额期次原值带入
    assert by_id[7][3] == 'percent'
    assert by_id[7][6] == pytest.approx(300.0)
    assert by_id[42][3] == 'fixed_amount'
    assert by_id[42][6] == pytest.approx(250.0)
    assert by_id[5][3] == 'percent'
    assert by_id[5][6] == pytest.approx(200.0)

    # 状态映射：cancelled 优先；full → billed；partial → planned
    assert by_id[5][8] == 'cancelled'
    assert by_id[7][8] == 'billed'
    assert by_id[42][8] == 'planned'
    # billed_amount 恒等
    assert by_id[7][9] == pytest.approx(300.0)
    assert by_id[5][9] == pytest.approx(100.0)

    # 显式写入历史 id 后，自增序列必须推到 MAX(id)
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "INSERT INTO sales_order_billing_plans (order_line_id, plan_no, "
            "billing_basis, due_date) VALUES (31, 9, 'percent', '2026-05-01')")
        assert cur.lastrowid == 43
    finally:
        conn.close()

    # 兼容视图可读，且三个写操作都被只读触发器拒绝
    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute(
            'SELECT COUNT(*) FROM sales_order_schedules_billing_compat'
        ).fetchone()[0]
        assert count == 3
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute('UPDATE sales_order_schedules_billing_compat '
                         'SET billed_amount = 1')
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute('INSERT INTO sales_order_schedules_billing_compat '
                         '(id) VALUES (99)')
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute('DELETE FROM sales_order_schedules_billing_compat')
    finally:
        conn.close()


def test_rollback_refuses_new_rows_then_succeeds(tmp_path):
    db_path = _make_db(tmp_path)
    assert v478.migrate(db_path, skip_backup=True) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO sales_order_billing_plans (order_line_id, plan_no, "
            "billing_basis, due_date) VALUES (31, 9, 'percent', '2026-05-01')")
        conn.commit()
    finally:
        conn.close()

    # flag off 期间新表若已有旧表之外的新行，S3 不允许回滚（会丢数据）
    assert v478.rollback(db_path) is False
    assert _query(db_path, 'SELECT COUNT(*) FROM sales_order_billing_plans'
                  )[0][0] == 4

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('DELETE FROM sales_order_billing_plans WHERE plan_no = 9')
        conn.commit()
    finally:
        conn.close()

    assert v478.rollback(db_path) is True
    assert _query(db_path, 'SELECT COUNT(*) FROM sales_order_billing_plans'
                  )[0][0] == 0
    assert _query(
        db_path,
        "SELECT name FROM sqlite_master WHERE type='view' "
        "AND name='sales_order_schedules_billing_compat'") == []