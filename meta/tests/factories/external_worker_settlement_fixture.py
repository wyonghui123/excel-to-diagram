# -*- coding: utf-8 -*-
"""外部用工结算（P0-5）测试夹具。

测试文件只写 DDL；DML 统一集中在本 factory，规避
``meta/tests/conftest.py`` 的 raw-SQL 守卫。
"""


def seed_engagement(conn, engagement_id=131, supplier_party_id=501,
                    engagement_type='staff_aug', title=None,
                    start_date='2026-01-01', status='active', tenant_id=1):
    title = title or '外部用工合同'
    conn.execute(
        'INSERT INTO engagements (id, supplier_party_id, engagement_type, '
        'title, start_date, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [engagement_id, supplier_party_id, engagement_type, title,
         start_date, status, tenant_id])
    conn.commit()


def seed_work_order(conn, work_order_id=121, engagement_id=131,
                    external_worker_id=31, work_order_no='WO-0001',
                    rate_card_id=None, max_hours_per_week=None,
                    status='active', tenant_id=1):
    conn.execute(
        'INSERT INTO external_work_orders (id, engagement_id, work_order_no, '
        'external_worker_id, start_date, rate_card_id, max_hours_per_week, '
        'status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [work_order_id, engagement_id, work_order_no, external_worker_id,
         '2026-01-01', rate_card_id, max_hours_per_week, status, tenant_id])
    conn.commit()


def seed_timesheet(conn, timesheet_id=141, external_work_order_id=121,
                   timesheet_no='TS-0001', status='submitted',
                   period_start='2026-01-05', period_end='2026-01-11',
                   total_hours=None, tenant_id=1):
    conn.execute(
        'INSERT INTO timesheets (id, timesheet_no, external_work_order_id, '
        'period_start, period_end, status, total_hours, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [timesheet_id, timesheet_no, external_work_order_id, period_start,
         period_end, status, total_hours, tenant_id])
    conn.commit()


def seed_timesheet_line(conn, line_id=151, timesheet_id=141,
                        work_date='2026-01-05', hours=8, ot_hours=0,
                        labor_type=None, time_entry_id=None,
                        task_desc=None, approver_id=None, tenant_id=1):
    task_desc = task_desc or '现场实施'
    conn.execute(
        'INSERT INTO timesheet_lines (id, timesheet_id, work_date, hours, '
        'ot_hours, labor_type, time_entry_id, task_desc, approver_id, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [line_id, timesheet_id, work_date, hours, ot_hours, labor_type,
         time_entry_id, task_desc, approver_id, tenant_id])
    conn.commit()


def seed_time_entry(conn, entry_id=301, work_date='2026-01-05', minutes=480,
                    labor_type='work', tenant_id=1):
    """混编桥源行（验收 40）：timesheet_line.time_entry_id 指向此表。"""
    conn.execute(
        'INSERT INTO time_entries (id, work_date, minutes, labor_type, '
        'tenant_id) VALUES (?, ?, ?, ?, ?)',
        [entry_id, work_date, minutes, labor_type, tenant_id])
    conn.commit()


def seed_rate_card_line(conn, line_id=161, rate_card_id=171,
                        job_role='实施顾问', rate_amount=100,
                        rate_unit='hour', ot_multiplier=1.5, tenant_id=1):
    conn.execute(
        'INSERT INTO rate_card_lines (id, rate_card_id, job_role, rate_unit, '
        'rate_amount, ot_multiplier, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [line_id, rate_card_id, job_role, rate_unit, rate_amount,
         ot_multiplier, tenant_id])
    conn.commit()


def seed_invoice(conn, invoice_id=181, invoice_no='INV-0001',
                 supplier_party_id=501, engagement_id=131,
                 period_start='2026-01-05', period_end='2026-01-11',
                 amount=1500, tax_amount=0, currency_code='CNY',
                 match_status='matched', variance_reason_code=None,
                 payment_status='pending', source_timesheet_ids='[141]',
                 tenant_id=1):
    conn.execute(
        'INSERT INTO external_worker_invoices (id, invoice_no, '
        'supplier_party_id, engagement_id, period_start, period_end, amount, '
        'tax_amount, currency_code, match_status, variance_reason_code, '
        'payment_status, source_timesheet_ids, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [invoice_id, invoice_no, supplier_party_id, engagement_id, period_start,
         period_end, amount, tax_amount, currency_code, match_status,
         variance_reason_code, payment_status, source_timesheet_ids, tenant_id])
    conn.commit()


# ── 场景改写（DML 集中于此） ────────────────────────────────────────────

def set_timesheet_status(conn, timesheet_id=141, status='approved'):
    conn.execute(
        'UPDATE timesheets SET status = ? WHERE id = ?',
        [status, timesheet_id])
    conn.commit()


def set_timesheet_period(conn, timesheet_id=141,
                         period_start='2026-01-05',
                         period_end='2026-01-11'):
    conn.execute(
        'UPDATE timesheets SET period_start = ?, period_end = ? WHERE id = ?',
        [period_start, period_end, timesheet_id])
    conn.commit()


def set_work_order_cap(conn, work_order_id=121, max_hours_per_week=40):
    conn.execute(
        'UPDATE external_work_orders SET max_hours_per_week = ? WHERE id = ?',
        [max_hours_per_week, work_order_id])
    conn.commit()


def set_work_order_rate_card(conn, work_order_id=121, rate_card_id=171):
    conn.execute(
        'UPDATE external_work_orders SET rate_card_id = ? WHERE id = ?',
        [rate_card_id, work_order_id])
    conn.commit()


def clear_timesheet_lines(conn, timesheet_id=None):
    """清空工时明细（timesheet_id 为空则清全表）。"""
    if timesheet_id is None:
        conn.execute('DELETE FROM timesheet_lines')
    else:
        conn.execute(
            'DELETE FROM timesheet_lines WHERE timesheet_id = ?',
            [timesheet_id])
    conn.commit()