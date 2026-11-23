"""v363 · 注册 inventory_issue 的 DOC_FLOW 边规则。

依据：plan §13.12.1（doc_flow_rules 注册 allocation_to_issue_line /
issue_line_to_inventory_txn / issue_line_to_asset_card）。

只做规则 upsert，不改表结构；幂等，可重复执行。
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v363__inventory_issue_doc_flow_rules'

RULES = (
    {
        'rule_id': 'allocation_to_issue_line',
        'source_bo': 'demand_allocation',
        'target_bo': 'inventory_issue_line',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'inventory_issue',
    },
    {
        'rule_id': 'issue_line_to_inventory_txn',
        'source_bo': 'inventory_issue_line',
        'target_bo': 'inventory_transaction',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'inventory_issue',
    },
    {
        'rule_id': 'issue_line_to_asset_card',
        'source_bo': 'inventory_issue_line',
        'target_bo': 'equipment',
        'source_qty_field': 'qty',
        # equipment 无数量列：边数量由 attach_edge 传入（逐件 1）
        'target_qty_field': '',
        'pool': 'inventory_issue',
    },
)


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v363] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v363] 注册 inventory_issue DOC_FLOW 规则')
        if not _table_exists(conn, 'doc_flow_rule'):
            raise RuntimeError('doc_flow_rule 表不存在')
        now = _now()
        conn.execute('BEGIN IMMEDIATE')
        for rule in RULES:
            conn.execute(
                """
                INSERT INTO doc_flow_rule
                    (rule_id, source_bo, target_bo, source_qty_field,
                     target_qty_field, pool, copied_fields, status,
                     field_map, split_key, target_line_bo, head_fk_field,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '', '', ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    source_bo=excluded.source_bo,
                    target_bo=excluded.target_bo,
                    source_qty_field=excluded.source_qty_field,
                    target_qty_field=excluded.target_qty_field,
                    pool=excluded.pool,
                    copied_fields=excluded.copied_fields,
                    updated_at=excluded.updated_at
                """,
                (rule['rule_id'], rule['source_bo'], rule['target_bo'],
                 rule['source_qty_field'], rule['target_qty_field'],
                 rule['pool'], json.dumps([], ensure_ascii=False), now, now))
            print('  - [OK] 规则 %s（%s → %s）'
                  % (rule['rule_id'], rule['source_bo'], rule['target_bo']))
        conn.commit()
        print('[v363] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v363] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v363 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for rule in RULES:
            row = conn.execute(
                'SELECT source_bo, target_bo, source_qty_field, target_qty_field, '
                'pool, status FROM doc_flow_rule WHERE rule_id=?',
                (rule['rule_id'],)).fetchone()
            if not row:
                print('[v363 verify] FAIL: 缺规则 %s' % rule['rule_id'])
                ok = False
                continue
            expected = (rule['source_bo'], rule['target_bo'],
                        rule['source_qty_field'], rule['target_qty_field'],
                        rule['pool'], 'active')
            if tuple(row) != expected:
                print('[v363 verify] FAIL: 规则不符 %s → %s'
                      % (rule['rule_id'], tuple(row)))
                ok = False
        print('[v363 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v363 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for rule in RULES:
            used = conn.execute(
                'SELECT 1 FROM doc_flow_edges WHERE rule_id=? LIMIT 1',
                (rule['rule_id'],)).fetchone() if _table_exists(conn, 'doc_flow_edges') else None
            if used:
                print('  - [KEEP] 规则 %s 已有边引用' % rule['rule_id'])
                continue
            conn.execute('DELETE FROM doc_flow_rule WHERE rule_id=?',
                         (rule['rule_id'],))
            print('  - [DROP] 规则 %s' % rule['rule_id'])
        conn.commit()
        print('[v363 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v363 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v363 inventory_issue 边规则')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
