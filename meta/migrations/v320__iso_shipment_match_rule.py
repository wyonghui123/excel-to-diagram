# -*- coding: utf-8 -*-
"""[v320 2026-11-20] 跨法人直发：shipment_line → 采购发票行消耗规则。

依据:
  docs/specs/spec-intercompany-iso-so-po-2026-11-20.md v1.7 §6.4 / §14.4
  docs/specs/spec-intercompany-iso-p2-2026-11-20/tasks.md T-3-1

背景:
  内部卖方按 SO 发货（shipment_line，物理落 delivery_lines），
  货物直发终端客户时买方没有收货事实，AP 只能以「卖方发运量」为锚。
  本规则让 ap_match 池以 shipment_line 为源，与 receipt_line 规则同构。

范围:
  doc_flow_rule 1 条：
    shipment_line_to_vendor_invoice_line
      shipment_line.qty → vendor_invoice_line.qty   pool=ap_match
  池登记已在 meta/core/doc_flow_schema.py 补齐（shipment_line 增加 POOL_AP_MATCH）。

幂等: 按 rule_id UPSERT；表 / 源对象缺失时 [SKIP] 不阻断。
回滚: 删除本规则。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v320__iso_shipment_match_rule'

RULE_TABLE = 'doc_flow_rule'

#: (rule_id, source_bo, target_bo, source_qty_field, target_qty_field, pool)
RULE = (
    'shipment_line_to_vendor_invoice_line',
    'shipment_line',
    'vendor_invoice_line',
    'qty',
    'qty',
    'ap_match',
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _do_rule(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, RULE_TABLE):
        print('  - [SKIP] 表 %s 不存在' % RULE_TABLE)
        return
    rule_id, source_bo, target_bo, src_qty, tgt_qty, pool = RULE
    if not _table_exists(conn, 'shipment_lines'):
        print('  - [SKIP] 视图 shipment_lines 不存在')
        return
    now = datetime.now().isoformat(timespec='seconds')
    conn.execute(
        'INSERT INTO %s (rule_id, source_bo, target_bo, source_qty_field, '
        ' target_qty_field, pool, status, field_map, split_key, target_line_bo, '
        ' head_fk_field, created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '', '', ?, ?) "
        'ON CONFLICT(rule_id) DO UPDATE SET '
        'source_bo=excluded.source_bo, target_bo=excluded.target_bo, '
        'source_qty_field=excluded.source_qty_field, '
        'target_qty_field=excluded.target_qty_field, pool=excluded.pool, '
        "status='active', updated_at=excluded.updated_at" % RULE_TABLE,
        (rule_id, source_bo, target_bo, src_qty, tgt_qty, pool, now, now))
    print('  - [UPSERT] 规则 %s（pool=%s）' % (rule_id, pool))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v320] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v320] 开始: 直发 AP 匹配规则')
        _do_rule(conn)
        conn.commit()
        print('[v320] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v320] 失败: %s' % e)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        return {'ok': False, 'error': 'DB 不存在: %s' % db_path}
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, RULE_TABLE):
            return {'ok': False, 'error': '缺表 %s' % RULE_TABLE}
        row = conn.execute(
            'SELECT pool, status FROM %s WHERE rule_id=?' % RULE_TABLE,
            (RULE[0],)).fetchone()
        if not row:
            return {'ok': False, 'error': '缺规则 %s' % RULE[0]}
        if row[0] != RULE[5] or row[1] != 'active':
            return {'ok': False, 'error': '规则字段不符: %s' % (row,)}
        return {'ok': True, 'error': None}
    finally:
        conn.close()


def rollback(db_path: Path) -> None:
    db_path = Path(db_path)
    if not db_path.exists():
        return
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, RULE_TABLE):
            conn.execute(
                'DELETE FROM %s WHERE rule_id=?' % RULE_TABLE, (RULE[0],))
        conn.commit()
        print('[v320] 回滚完成（删除规则 %s）' % RULE[0])
    except Exception as e:
        conn.rollback()
        print('[v320] 回滚失败: %s' % e)
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    from meta.core.db_path import get_meta_db_path
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else get_meta_db_path()
    print('DB: %s' % target)
    print('migrate -> %s' % migrate(target))
    print('verify  -> %s' % verify(target))
