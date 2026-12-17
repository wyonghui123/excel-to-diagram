# -*- coding: utf-8 -*-
"""v601 —— HCM 外部劳动力取号序列播种。

补齐 classification_review / external_work_order / external_worker_asset /
security_access / timesheet 的顶层 ``numbering`` + ``seeds.numbering`` 后，
在 number_sequences 播种对应序列，统一由 DocumentNumberService 取号。

幂等：先查 code 再插，重复执行打印 [SKIP]。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v601__hcm_external_worker_numbering'

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCES = (
    ('CR', '用工分类复核编号', 'CR-{DATE:yyyymm}-{SEQ:4}',
     'review_date', 1, 'error', '用工分类复核编号：CR-年月-4 位流水'),
    ('EWO', '外部派工单编号', 'EWO-{DATE:yyyymm}-{SEQ:4}',
     'start_date', 1, 'error', '外部派工单编号：EWO-年月-4 位流水'),
    ('EWA', '外部人员资产领用编号', 'EWA-{DATE:yyyymm}-{SEQ:4}',
     'issued_at', 1, 'error', '外部人员资产领用编号：EWA-年月-4 位流水'),
    ('ACC', '门禁权限编号', 'ACC-{DATE:yyyymm}-{SEQ:4}',
     'granted_at', 1, 'error', '门禁权限编号：ACC-年月-4 位流水'),
    ('TS', '工时单编号', 'TS-{DATE:yyyymm}-{SEQ:4}',
     'period_start', 1, 'error', '工时单编号：TS-年月-4 位流水'),
)


def _exists(conn, code):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', (code,)).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    """在已打开连接上播种编号序列（SQLite / PG 共用；事务由调用方控制）。"""
    for row in NUMBER_SEQUENCES:
        code = row[0]
        if _exists(conn, code):
            print('  - [SKIP] 编号序列 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO number_sequences '
            '(code, name, pattern, scope_fields, date_field, start_value, '
            ' on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, CURRENT_TIMESTAMP)",
            row)
        print('  - [NEW] 编号序列 %s' % code)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v601] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v601] 开始: HCM 外部劳动力取号序列播种')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v601] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v601] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v601 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        missing = [row[0] for row in NUMBER_SEQUENCES
                   if not _exists(conn, row[0])]
        if missing:
            print('[v601 verify] FAIL: 缺编号序列 %s' % missing)
            return False
        print('[v601 verify] PASS')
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
        print('[v601 rollback] 已删除编号序列: %s' % (', '.join(deleted) or '无'))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v601 rollback] 失败: %s' % exc)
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
