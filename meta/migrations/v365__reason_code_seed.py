# -*- coding: utf-8 -*-
"""[v365 2026-11-25] reason_codes 种子（T12）。

依据: docs/specs/spec-mes-masterdata-2026-11-24.md §23（种子走 migration，不直连共享库）
      + tasks T12（13 行：production / quality / wms / transport / common）。

幂等: (scope, code) 存在即 [SKIP]；sort_order 按 scope 内 10/20/30…递增。
回滚: 只删本脚本写入的 13 个 (scope, code)。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v365__reason_code_seed'

#: (scope, code, name, category)
SEEDS = (
    ('production', 'SCRAP_MATERIAL', '物料报废', 'scrap'),
    ('production', 'SCRAP_PROCESS', '工艺报废', 'scrap'),
    ('production', 'DEVIATION_PROCESS', '工艺偏差', 'deviation'),
    ('production', 'DOWNTIME_EQUIP', '设备停机', 'downtime'),
    ('production', 'DOWNTIME_MATERIAL', '缺料停机', 'downtime'),
    ('quality', 'REJECT_INCOMING', '来料拒收', 'reject'),
    ('quality', 'REJECT_FINAL', '终检拒收', 'reject'),
    ('quality', 'DEVIATION_DIMENSION', '尺寸偏差', 'deviation'),
    ('wms', 'SCRAP_DAMAGED', '破损报废', 'scrap'),
    ('wms', 'EXCEPTION_COUNT_DIFF', '盘点差异', 'exception'),
    ('transport', 'DISCREPANCY_QTY', '数量差异', 'exception'),
    ('transport', 'DISCREPANCY_DAMAGE', '货损', 'exception'),
    ('common', 'OTHER', '其他', 'exception'),
)

_SCOPE_STEP = 10


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _next_sort_order(conn: sqlite3.Connection, scope: str, fallback: int) -> int:
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM reason_codes WHERE scope = ?',
        (scope,),
    ).fetchone()
    current = int(row[0] or 0)
    return current + _SCOPE_STEP if current else fallback


def migrate(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v365] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, 'reason_codes'):
            print('[v365] reason_codes 不存在，请先执行 schema 生成')
            return False
        print('[v365] 写入 reason_codes 种子')
        conn.execute('BEGIN IMMEDIATE')
        scope_seq = {}
        for scope, code, name, category in SEEDS:
            exists = conn.execute(
                'SELECT 1 FROM reason_codes WHERE scope = ? AND code = ?',
                (scope, code),
            ).fetchone()
            if exists:
                print('  - [SKIP] %s.%s 已存在' % (scope, code))
                continue
            if scope not in scope_seq:
                scope_seq[scope] = _next_sort_order(
                    conn, scope, (list(dict.fromkeys(s[0] for s in SEEDS))
                                  .index(scope) + 1) * 100)
            scope_seq[scope] += _SCOPE_STEP
            conn.execute(
                "INSERT INTO reason_codes (scope, code, name, category, "
                "is_active, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 1, ?, datetime('now'), datetime('now'))",
                (scope, code, name, category, scope_seq[scope]),
            )
            print('  - [NEW] %s.%s %s' % (scope, code, name))
        conn.commit()
        print('[v365] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v365] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v365 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for scope, code, _name, category in SEEDS:
            row = conn.execute(
                'SELECT category, is_active FROM reason_codes '
                'WHERE scope = ? AND code = ?', (scope, code)).fetchone()
            if not row:
                print('[v365 verify] FAIL: 缺 %s.%s' % (scope, code))
                ok = False
                continue
            if row[0] != category or int(row[1]) != 1:
                print('[v365 verify] FAIL: %s.%s 字段不符 %s'
                      % (scope, code, row))
                ok = False
        total = conn.execute('SELECT COUNT(*) FROM reason_codes').fetchone()[0]
        print('[v365 verify]', 'PASS' if ok else 'FAIL', 'rows=%s' % total)
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v365 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        removed = 0
        for scope, code, _name, _category in SEEDS:
            cursor = conn.execute(
                'DELETE FROM reason_codes WHERE scope = ? AND code = ?',
                (scope, code))
            removed += cursor.rowcount or 0
        conn.commit()
        print('[v365 rollback] 删除 %s 行' % removed)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v365 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v365 reason_codes 种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
