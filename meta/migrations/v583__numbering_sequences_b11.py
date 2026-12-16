# -*- coding: utf-8 -*-
"""v583 —— B11 波次取号序列播种（spec-domain-rule-config-completion-p2 §5）。

wave 画像补齐 ``document.numbering``（WAVE_NO：WV-yyyyMMdd-6 位，日期字段
created_at）后，在 number_sequences 播种对应序列，统一由
DocumentNumberService 取号（序列未配置时服务回落旧格式）。

幂等：先查 code 再插，重复执行打印 [SKIP]。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v583__numbering_sequences_b11'

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCES = (
    ('WAVE_NO', '波次编号', 'WV-{DATE:yyyymmdd}-{SEQ:6}',
     'created_at', 1, 'error', '波次取号：WV-日期-6 位流水'),
)


def _exists(conn, code):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', (code,)).fetchone()
    return row is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v583] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v583] 开始: B11 波次取号序列播种')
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
        print('[v583] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v583] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v583 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        missing = [row[0] for row in NUMBER_SEQUENCES
                   if not _exists(conn, row[0])]
        if missing:
            print('[v583 verify] FAIL: 缺编号序列 %s' % missing)
            return False
        print('[v583 verify] PASS')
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
        print('[v583 rollback] 已删除编号序列: %s' % (', '.join(deleted) or '无'))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v583 rollback] 失败: %s' % exc)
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
