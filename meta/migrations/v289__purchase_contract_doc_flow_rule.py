# -*- coding: utf-8 -*-
"""[v289 2026-11-16] 采购合同释放规则（doc_flow_rule: purchase_contract_line_release）

依据:
  docs/specs/spec-purchase-contract-object-model-2026-11-16.md
  §6.1 规则定义 / §6.2 池常量 / §6.5 release 落订单行 / §14.1 文件清单

内容:
  1 条 doc_flow_rule（ON CONFLICT(rule_id) DO UPDATE，幂等）:
    purchase_contract_line_release
        purchase_contract_line.contract_qty → purchase_order_line.qty
        pool=purchase_contract
      attach 模式使用（订单行已存在，只写边，不新建/不改写目标行）；
      head_fk_field=order_id 仅作溯源，target_line_bo / split_key / field_map 均空。

  copied_fields 留空：源行 purchase_contract_line 无 supplier_party_id（该字段在合同头），
  引擎要求声明字段同时存在于源与目标 BO，否则抛 COPY_FIELD_MISSING；
  供应商一致性由守卫 G-PC-3 在合同头层面校验（spec §7.2）。

  display_fields=["line_no"]：溯源展示取源行自有字段（contract_no 属合同头，不在源行）。

幂等: 规则 ON CONFLICT DO UPDATE。
回滚: 删除该条规则。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from meta.core.doc_flow_schema import POOL_PURCHASE_CONTRACT  # noqa: E402

MIGRATION_NAME = 'v289__purchase_contract_doc_flow_rule'

RULE_TABLE = 'doc_flow_rule'

#: (rule_id, source_bo, target_bo, source_qty_field, target_qty_field,
#:  head_fk_field, display_fields)
RULE = (
    'purchase_contract_line_release',
    'purchase_contract_line',
    'purchase_order_line',
    'contract_qty',
    'qty',
    'order_id',
    '["line_no"]',
)

RULE_ID = RULE[0]


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v289（不 commit / 不 close）。"""
    try:
        print('[v289] 开始: 采购合同释放规则')
        if not _table_exists(conn, RULE_TABLE):
            print('[v289] SKIP: %s 表不存在（未写规则）' % RULE_TABLE)
            return True
        (rule_id, source_bo, target_bo, qty_field, target_qty_field,
         head_fk_field, display_fields) = RULE
        now = datetime.now().isoformat(timespec='seconds')
        conn.execute(
            """
            INSERT INTO doc_flow_rule
                (rule_id, source_bo, target_bo, source_qty_field, target_qty_field,
                 pool, status, field_map, copied_fields, split_key, target_line_bo,
                 head_fk_field, display_fields, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '[]', '', ?, ?, ?, ?)
            ON CONFLICT(rule_id) DO UPDATE SET
                source_bo=excluded.source_bo,
                target_bo=excluded.target_bo,
                source_qty_field=excluded.source_qty_field,
                target_qty_field=excluded.target_qty_field,
                pool=excluded.pool,
                status='active',
                field_map=excluded.field_map,
                copied_fields=excluded.copied_fields,
                split_key=excluded.split_key,
                target_line_bo=excluded.target_line_bo,
                head_fk_field=excluded.head_fk_field,
                display_fields=excluded.display_fields,
                updated_at=excluded.updated_at
            """,
            (rule_id, source_bo, target_bo, qty_field, target_qty_field,
             POOL_PURCHASE_CONTRACT, head_fk_field, display_fields, now, now))
        print('[v289] UPSERT: 规则 %s（pool=%s）' % (rule_id, POOL_PURCHASE_CONTRACT))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v289] 开始: 采购合同释放规则')
    conn = _connect(db_path)
    try:
        if not migrate_conn(conn):
            return False
        conn.commit()
        return True
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    """在既有连接上校验 v289（不 close）。"""
    problems = []
    if not _table_exists(conn, RULE_TABLE):
        problems.append('缺少表 %s' % RULE_TABLE)
    else:
        (rule_id, source_bo, target_bo, qty_field, target_qty_field,
         head_fk_field, display_fields) = RULE
        row = conn.execute(
            'SELECT source_bo, target_bo, source_qty_field, target_qty_field, '
            'pool, status, head_fk_field, display_fields '
            'FROM %s WHERE rule_id = ?' % RULE_TABLE, [rule_id]).fetchone()
        if not row:
            problems.append('缺少规则 %s' % rule_id)
        else:
            expected = (source_bo, target_bo, qty_field, target_qty_field,
                        POOL_PURCHASE_CONTRACT, 'active', head_fk_field,
                        display_fields)
            if tuple(row) != expected:
                problems.append('规则 %s 配置漂移: %r（期望 %r）'
                                % (rule_id, tuple(row), expected))

    if problems:
        for problem in problems:
            print('[v289] FAIL: %s' % problem)
        return False
    print('[v289] PASS: 规则 %s 齐备' % RULE_ID)
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """在既有连接上回滚 v289（不 commit / 不 close）。"""
    try:
        if _table_exists(conn, RULE_TABLE):
            conn.execute('DELETE FROM %s WHERE rule_id = ?' % RULE_TABLE, [RULE_ID])
        print('[v289] 完成: 已删除规则 %s' % RULE_ID)
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v289] 开始回滚: 删除采购合同释放规则')
    conn = _connect(db_path)
    try:
        if not rollback_conn(conn):
            return False
        conn.commit()
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)
