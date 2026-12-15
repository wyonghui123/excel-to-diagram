# -*- coding: utf-8 -*-
"""v580 —— B3 单据画像取号序列播种（spec-domain-rule-config-completion §5.1）。

7 个已声明 `document.number_field` 但缺 `document.numbering` 的对象补齐序列声明后，
同步在 number_sequences 播种对应序列（沿用旧格式前缀与日期字段）：

  · ENGINEERING_CHANGE_NO  EC-yyyyMM-4 位   （created_at）
  · FULFILLMENT_ORDER_NO   FO-yyyyMM-3 位   （planned_date）
  · PAYSLIP_NO             PS-yyyyMM-6 位   （period_start）
  · REQUISITION_NO         RQ-yyyyMMdd-6 位 （created_at）
  · SERVICE_REQUEST_NO     SR-yyyyMMdd-6 位 （created_at）
  · SUPPLIER_FORM_RESPONSE_NO SFR-yyyyMM-6 位（created_at）
  · WORK_ORDER_NO          WO-yyyyMM-4 位   （opened_at）
  · WORK_PLAN_NO           WP-yyyy-5 位      （created_at；B5 work_plan 种子对齐）

幂等：先查 code 再插，重复执行打印 [SKIP]。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v580__numbering_sequences_b3'

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCES = (
    ('ENGINEERING_CHANGE_NO', '工程变更单编号', 'EC-{DATE:yyyymm}-{SEQ:4}',
     'created_at', 1, 'error', '工程变更单取号：EC-日期-4 位流水'),
    ('FULFILLMENT_ORDER_NO', '履约单编号', 'FO-{DATE:yyyymm}-{SEQ:3}',
     'planned_date', 1, 'error', '履约单取号：FO-日期-3 位流水'),
    ('PAYSLIP_NO', '工资条编号', 'PS-{DATE:yyyymm}-{SEQ:6}',
     'period_start', 1, 'error', '工资条取号：PS-日期-6 位流水'),
    ('REQUISITION_NO', '采购申请编号', 'RQ-{DATE:yyyymmdd}-{SEQ:6}',
     'created_at', 1, 'error', '采购申请取号：RQ-日期-6 位流水'),
    ('SERVICE_REQUEST_NO', '服务请求编号', 'SR-{DATE:yyyymmdd}-{SEQ:6}',
     'created_at', 1, 'error', '服务请求取号：SR-日期-6 位流水'),
    ('SUPPLIER_FORM_RESPONSE_NO', '供应商问卷应答编号', 'SFR-{DATE:yyyymm}-{SEQ:6}',
     'created_at', 1, 'error', '供应商问卷应答取号：SFR-日期-6 位流水'),
    ('WORK_ORDER_NO', '服务工单编号', 'WO-{DATE:yyyymm}-{SEQ:4}',
     'opened_at', 1, 'error', '服务工单取号：WO-日期-4 位流水'),
    ('WORK_PLAN_NO', '作业计划编号', 'WP-{DATE:yyyy}-{SEQ:5}',
     'created_at', 1, 'error', '作业计划取号：WP-年度-5 位流水'),
)


def _exists(conn, code):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', (code,)).fetchone()
    return row is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v580] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v580] 开始: B3 取号序列播种')
        conn.execute('BEGIN IMMEDIATE')
        for row in NUMBER_SEQUENCES:
            code = row[0]
            if _exists(conn, code):
                print('  - [SKIP] 编号序列 %s 已存在' % code)
                continue
            conn.execute(
                'INSERT INTO number_sequences '
                '(code, name, pattern, scope_fields, date_field, start_value, '
                ' on_exhaust, preview, status, description, created_at) '
                "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
                row)
            print('  - [NEW] 编号序列 %s' % code)
        conn.commit()
        print('[v580] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v580] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v580 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        missing = [row[0] for row in NUMBER_SEQUENCES
                   if not _exists(conn, row[0])]
        if missing:
            print('[v580 verify] FAIL: 缺编号序列 %s' % missing)
            return False
        print('[v580 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        deleted = []
        for row in NUMBER_SEQUENCES:
            if _exists(conn, row[0]):
                conn.execute('DELETE FROM number_sequences WHERE code = ?', (row[0],))
                deleted.append(row[0])
        conn.commit()
        print('[v580 rollback] 已删除编号序列: %s' % (', '.join(deleted) or '无'))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v580 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
