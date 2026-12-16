# -*- coding: utf-8 -*-
"""HU 五方一致性只读扫描（Spec hu-operations-hardening Phase 0）。

口径:
  · 只读：只执行 SELECT / PRAGMA，不写库、不修数据。
  · 容错：表或列不存在（旧库未升级）时跳过对应检查并记录 skipped。
  · 五方：handling_unit_items ↔ inventory_balances ↔ serial_numbers
          ↔ document_hu_links ↔ handling_units.status。
  · 输出结构化 findings，供 doctor 与基线报告复用。

检查码:
  SHELL_HU                  有 parent_hu_id 但父箱无对应 items 行（壳箱）
  DUAL_PARENT               同一子箱出现在两个父箱的 items 中
  ORPHAN_CHILD_LINK         items 子箱行与子箱 parent_hu_id 不一致
  ROOT_MISMATCH             root_hu_id 与父链推导根不一致
  HU_PARENT_CYCLE           父子链成环
  EMPTY_SEALED              sealed/shipped 但无任何内容行
  SERIAL_MISSING            内容行引用的序列不存在
  SERIAL_LOCATION_MISMATCH  sealed 箱内序列库位与箱库位不一致
  SHIPPED_SERIAL_IN_STORES  HU 已发运但箱内序列仍 in_stores
  DUP_EVENT                 事件幂等键重复（不含 child_hu_id 的历史口径）
  DUP_REVERSAL              同一源事件被反冲多次（列存在时）
  LINK_ORPHAN               document_hu_links 指向不存在的 HU
  BALANCE_SHORTAGE          sealed 箱内物料数量超过该库位余额
  IN_TRANSIT_LEGACY         仍在用 in_transit 状态的历史 HU（信息项）
"""
from meta.core.metadata_resolver import MetadataResolver

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_query

HU_TABLE = MetadataResolver.table_name('handling_unit', 'handling_units')
ITEM_TABLE = MetadataResolver.table_name('handling_unit_item', 'handling_unit_items')
TX_TABLE = MetadataResolver.table_name('hu_transaction', 'hu_transactions')
SERIAL_TABLE = MetadataResolver.table_name('serial_number', 'serial_numbers')
BALANCE_TABLE = MetadataResolver.table_name('inventory_balance', 'inventory_balances')
LINK_TABLE = MetadataResolver.table_name('document_hu_link', 'document_hu_links')

#: 单个检查码最多输出的明细条数，防止扫描报告失控
MAX_PER_CODE = 500

SEVERITY_HIGH = 'high'
SEVERITY_MEDIUM = 'medium'
SEVERITY_INFO = 'info'


def _finding(code: str, severity: str, message: str,
             **fields) -> Dict[str, Any]:
    row = {'code': code, 'severity': severity, 'message': message}
    row.update({k: v for k, v in fields.items() if v is not None})
    return row


class HuConsistencyService:
    """只读一致性扫描；构造参数只需提供 `.query(sql, params)`。"""

    def __init__(self, ds: Any):
        self.ds = ds
        self._tables = self._load_tables()

    # ------------------------------------------------------------------
    # 基础设施
    # ------------------------------------------------------------------
    def _load_tables(self) -> set:
        try:
            rows = self.ds.query(
                "SELECT name FROM sqlite_master WHERE type = 'table'")
            return {row.get('name') for row in rows}
        except sqlite3.Error:
            return set()

    def _has_table(self, table: str) -> bool:
        return table in self._tables

    def _columns(self, table: str) -> set:
        if not self._has_table(table):
            return set()
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table)
            return {row.get('name') for row in rows}
        except sqlite3.Error:
            return set()

    def _scoped_run(self, check: str, sql: str, params: Optional[list],
             builder, checks: Dict[str, str]) -> List[Dict[str, Any]]:
        """执行一条检查 SQL；失败记 skipped，不中断整体扫描。"""
        if not self._has_table(HU_TABLE):
            checks[check] = 'skipped:no_hu_table'
            return []
        try:
            rows = tenant_scoped_query(self.ds, sql, list(params or []))
        except sqlite3.Error as exc:  # 旧库缺列/缺表
            checks[check] = 'skipped:%s' % exc
            return []
        checks[check] = 'ok'
        findings: List[Dict[str, Any]] = []
        for row in rows[:MAX_PER_CODE]:
            findings.append(builder(row))
        if len(rows) > MAX_PER_CODE:
            checks[check] = 'truncated:%s' % len(rows)
        return findings

    # ------------------------------------------------------------------
    # 扫描入口
    # ------------------------------------------------------------------
    def scan(self, org_id: Any = None) -> Dict[str, Any]:
        """全量扫描；org_id 为空表示所有组织。"""
        checks: Dict[str, str] = {}
        findings: List[Dict[str, Any]] = []
        params: List[Any] = []
        org_filter = ''
        if org_id not in (None, '', 0, '0'):
            org_filter = ' AND h.org_id = ?'
            params = [org_id]

        if not self._has_table(HU_TABLE):
            return {
                'generated_at': now_str(),
                'org_id': org_id,
                'summary': {'total': 0, 'by_code': {}, 'by_severity': {},
                            'checks': {HU_TABLE: 'skipped:no_table'}},
                'findings': [],
            }

        findings += self._check_shell_hu(org_filter, params, checks)
        findings += self._check_dual_parent(org_filter, params, checks)
        findings += self._check_orphan_child_link(org_filter, params, checks)
        findings += self._check_root(org_filter, params, checks)
        findings += self._check_empty_sealed(org_filter, params, checks)
        findings += self._check_serial(org_filter, params, checks)
        findings += self._check_serial_location(org_filter, params, checks)
        findings += self._check_shipped_serial(org_filter, params, checks)
        findings += self._check_dup_event(org_filter, params, checks)
        findings += self._check_dup_reversal(checks)
        findings += self._check_link_orphan(org_filter, params, checks)
        findings += self._check_balance_shortage(org_filter, params, checks)
        findings += self._check_in_transit(org_filter, params, checks)

        by_code: Dict[str, int] = {}
        by_severity: Dict[str, int] = {}
        for item in findings:
            by_code[item['code']] = by_code.get(item['code'], 0) + 1
            by_severity[item['severity']] = \
                by_severity.get(item['severity'], 0) + 1
        return {
            'generated_at': now_str(),
            'org_id': org_id,
            'summary': {'total': len(findings), 'by_code': by_code,
                        'by_severity': by_severity, 'checks': checks},
            'findings': findings,
        }

    # ------------------------------------------------------------------
    # 各检查项
    # ------------------------------------------------------------------
    def _check_shell_hu(self, org_filter, params, checks):
        sql = """
SELECT h.id AS hu_id, h.hu_no, h.org_id, h.parent_hu_id, h.status
FROM handling_units h
WHERE h.parent_hu_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM handling_unit_items i
      WHERE i.child_hu_id = h.id AND i.hu_id = h.parent_hu_id
  )%s
ORDER BY h.id""" % org_filter
        return self._scoped_run('SHELL_HU', sql, params, lambda r: _finding(
            'SHELL_HU', SEVERITY_HIGH,
            '子箱有父箱但父箱无装箱行（壳箱）',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            parent_hu_id=r['parent_hu_id']), checks)

    def _check_dual_parent(self, org_filter, params, checks):
        sql = """
SELECT i.child_hu_id, COUNT(DISTINCT i.hu_id) AS parent_count,
       GROUP_CONCAT(DISTINCT i.hu_id) AS parent_ids,
       MAX(h.org_id) AS org_id, MAX(h.hu_no) AS hu_no
FROM handling_unit_items i
LEFT JOIN handling_units h ON h.id = i.child_hu_id
WHERE i.content_type = 'hu' AND i.child_hu_id IS NOT NULL%s
GROUP BY i.child_hu_id
HAVING COUNT(DISTINCT i.hu_id) > 1
ORDER BY i.child_hu_id""" % org_filter.replace('h.org_id', 'h.org_id')
        return self._scoped_run('DUAL_PARENT', sql, params, lambda r: _finding(
            'DUAL_PARENT', SEVERITY_HIGH,
            '同一子箱被 %s 个父箱引用' % r['parent_count'],
            org_id=r['org_id'], hu_id=r['child_hu_id'], hu_no=r['hu_no'],
            parent_ids=r['parent_ids']), checks)

    def _check_orphan_child_link(self, org_filter, params, checks):
        sql = """
SELECT i.hu_id AS parent_hu_id, i.child_hu_id,
       c.parent_hu_id AS child_parent_hu_id, h.org_id, h.hu_no
FROM handling_unit_items i
LEFT JOIN handling_units c ON c.id = i.child_hu_id
LEFT JOIN handling_units h ON h.id = i.hu_id
WHERE i.content_type = 'hu' AND i.child_hu_id IS NOT NULL
  AND (c.id IS NULL OR c.parent_hu_id IS NULL
       OR c.parent_hu_id <> i.hu_id)%s
ORDER BY i.hu_id, i.child_hu_id""" % org_filter
        return self._scoped_run('ORPHAN_CHILD_LINK', sql, params, lambda r: _finding(
            'ORPHAN_CHILD_LINK', SEVERITY_HIGH,
            '子箱行与子箱 parent_hu_id 不一致',
            org_id=r['org_id'], hu_id=r['child_hu_id'], hu_no=r['hu_no'],
            parent_hu_id=r['parent_hu_id'],
            child_parent_hu_id=r['child_parent_hu_id']), checks)

    def _check_root(self, org_filter, params, checks):
        sql = """
SELECT h.id AS hu_id, h.hu_no, h.org_id, h.parent_hu_id, h.root_hu_id
FROM handling_units h WHERE 1 = 1%s ORDER BY h.id""" % org_filter
        if not self._has_table(HU_TABLE):
            checks['ROOT_MISMATCH'] = 'skipped:no_hu_table'
            return []
        try:
            rows = tenant_scoped_query(self.ds, sql, params)
        except sqlite3.Error as exc:
            checks['ROOT_MISMATCH'] = 'skipped:%s' % exc
            return []
        parents = {r['hu_id']: r['parent_hu_id'] for r in rows}
        findings: List[Dict[str, Any]] = []
        cycle_reported = set()
        for row in rows:
            hu_id = row['hu_id']
            current, hops = hu_id, 0
            while parents.get(current):
                hops += 1
                current = parents[current]
                if hops > 100 or current in cycle_reported:
                    findings.append(_finding(
                        'HU_PARENT_CYCLE', SEVERITY_HIGH,
                        '父子链成环或过深', org_id=row['org_id'],
                        hu_id=hu_id, hu_no=row['hu_no']))
                    cycle_reported.add(hu_id)
                    current = None
                    break
            if current is not None and row['root_hu_id'] != current:
                findings.append(_finding(
                    'ROOT_MISMATCH', SEVERITY_MEDIUM,
                    'root_hu_id 与父链推导根不一致',
                    org_id=row['org_id'], hu_id=hu_id, hu_no=row['hu_no'],
                    root_hu_id=row['root_hu_id'], expected_root_id=current))
            if len(findings) >= MAX_PER_CODE:
                checks['ROOT_MISMATCH'] = 'truncated'
                break
        else:
            checks['ROOT_MISMATCH'] = 'ok'
        return findings

    def _check_empty_sealed(self, org_filter, params, checks):
        sql = """
SELECT h.id AS hu_id, h.hu_no, h.org_id, h.status
FROM handling_units h
WHERE h.status IN ('sealed', 'shipped')
  AND NOT EXISTS (
      SELECT 1 FROM handling_unit_items i WHERE i.hu_id = h.id
  )%s
ORDER BY h.id""" % org_filter
        return self._scoped_run('EMPTY_SEALED', sql, params, lambda r: _finding(
            'EMPTY_SEALED', SEVERITY_HIGH,
            '已密封/已发运但没有任何内容行',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            status=r['status']), checks)

    def _check_serial(self, org_filter, params, checks):
        if not self._has_table(SERIAL_TABLE):
            checks['SERIAL_MISSING'] = 'skipped:no_serial_table'
            return []
        sql = """
SELECT i.hu_id, i.serial_id, h.hu_no, h.org_id
FROM handling_unit_items i
LEFT JOIN serial_numbers s ON s.id = i.serial_id
JOIN handling_units h ON h.id = i.hu_id
WHERE i.serial_id IS NOT NULL AND s.id IS NULL%s
ORDER BY i.hu_id""" % org_filter
        return self._scoped_run('SERIAL_MISSING', sql, params, lambda r: _finding(
            'SERIAL_MISSING', SEVERITY_HIGH, '箱内序列不存在',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            serial_id=r['serial_id']), checks)

    def _check_serial_location(self, org_filter, params, checks):
        if not self._has_table(SERIAL_TABLE):
            checks['SERIAL_LOCATION_MISMATCH'] = 'skipped:no_serial_table'
            return []
        sql = """
SELECT i.hu_id, i.serial_id, s.serial_no, s.current_location_id,
       h.location_id, h.hu_no, h.org_id
FROM handling_unit_items i
JOIN serial_numbers s ON s.id = i.serial_id
JOIN handling_units h ON h.id = i.hu_id
WHERE h.status = 'sealed' AND h.location_id IS NOT NULL
  AND s.usage_status = 'in_stores'
  AND (s.current_location_id IS NULL
       OR s.current_location_id <> h.location_id)%s
ORDER BY i.hu_id""" % org_filter
        return self._scoped_run('SERIAL_LOCATION_MISMATCH', sql, params, lambda r: _finding(
            'SERIAL_LOCATION_MISMATCH', SEVERITY_MEDIUM,
            '封箱内序列库位与箱库位不一致',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            serial_id=r['serial_id'], serial_no=r['serial_no'],
            serial_location_id=r['current_location_id'],
            hu_location_id=r['location_id']), checks)

    def _check_shipped_serial(self, org_filter, params, checks):
        if not self._has_table(SERIAL_TABLE):
            checks['SHIPPED_SERIAL_IN_STORES'] = 'skipped:no_serial_table'
            return []
        sql = """
SELECT i.hu_id, i.serial_id, s.serial_no, s.usage_status,
       h.hu_no, h.org_id
FROM handling_unit_items i
JOIN serial_numbers s ON s.id = i.serial_id
JOIN handling_units h ON h.id = i.hu_id
WHERE h.status = 'shipped' AND s.usage_status = 'in_stores'%s
ORDER BY i.hu_id""" % org_filter
        return self._scoped_run('SHIPPED_SERIAL_IN_STORES', sql, params, lambda r: _finding(
            'SHIPPED_SERIAL_IN_STORES', SEVERITY_MEDIUM,
            '容器已发运但箱内序列仍为在库',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            serial_id=r['serial_id'], serial_no=r['serial_no']), checks)

    def _check_dup_event(self, org_filter, params, checks):
        if not self._has_table(TX_TABLE):
            checks['DUP_EVENT'] = 'skipped:no_tx_table'
            return []
        sql = """
SELECT t.hu_id, t.txn_type,
       COALESCE(t.doc_type, '') AS doc_type,
       COALESCE(t.doc_id, 0) AS doc_id,
       COALESCE(t.line_id, 0) AS line_id,
       COALESCE(t.serial_id, 0) AS serial_id,
       COALESCE(t.child_hu_id, 0) AS child_hu_id,
       COUNT(*) AS cnt, GROUP_CONCAT(t.id) AS txn_ids,
       MAX(h.org_id) AS org_id, MAX(h.hu_no) AS hu_no
FROM hu_transactions t
LEFT JOIN handling_units h ON h.id = t.hu_id
WHERE 1 = 1%s
GROUP BY t.hu_id, t.txn_type, COALESCE(t.doc_type, ''),
         COALESCE(t.doc_id, 0), COALESCE(t.line_id, 0),
         COALESCE(t.serial_id, 0), COALESCE(t.child_hu_id, 0)
HAVING COUNT(*) > 1
ORDER BY t.hu_id""" % org_filter
        return self._scoped_run('DUP_EVENT', sql, params, lambda r: _finding(
            'DUP_EVENT', SEVERITY_MEDIUM,
            '同幂等键事件重复 %s 条' % r['cnt'],
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            txn_type=r['txn_type'], doc_type=r['doc_type'],
            doc_id=r['doc_id'], txn_ids=r['txn_ids']), checks)

    def _check_dup_reversal(self, checks):
        if not self._has_table(TX_TABLE):
            checks['DUP_REVERSAL'] = 'skipped:no_tx_table'
            return []
        if 'reversal_of_hu_transaction_id' not in self._columns(TX_TABLE):
            checks['DUP_REVERSAL'] = 'skipped:no_column'
            return []
        sql = """
SELECT reversal_of_hu_transaction_id AS source_txn_id,
       COUNT(*) AS cnt, GROUP_CONCAT(id) AS txn_ids
FROM hu_transactions
WHERE reversal_of_hu_transaction_id IS NOT NULL
GROUP BY reversal_of_hu_transaction_id
HAVING COUNT(*) > 1"""
        return self._scoped_run('DUP_REVERSAL', sql, [], lambda r: _finding(
            'DUP_REVERSAL', SEVERITY_HIGH,
            '同一源事件被反冲 %s 次' % r['cnt'],
            source_txn_id=r['source_txn_id'], txn_ids=r['txn_ids']), checks)

    def _check_link_orphan(self, org_filter, params, checks):
        if not self._has_table(LINK_TABLE):
            checks['LINK_ORPHAN'] = 'skipped:no_link_table'
            return []
        org_col = 'l.org_id' if 'org_id' in self._columns(LINK_TABLE) else 'NULL'
        sql = """
SELECT l.id AS link_id, l.doc_type, l.doc_id, l.line_id, l.hu_id,
       l.link_type, %s AS org_id
FROM document_hu_links l
LEFT JOIN handling_units h ON h.id = l.hu_id
WHERE h.id IS NULL%s
ORDER BY l.id""" % (org_col, org_filter.replace('h.org_id', org_col)
                    if 'org_id' in self._columns(LINK_TABLE) else '')
        return self._scoped_run('LINK_ORPHAN', sql, params, lambda r: _finding(
            'LINK_ORPHAN', SEVERITY_HIGH, '单据容器关系指向不存在的容器',
            org_id=r['org_id'], doc_type=r['doc_type'], doc_id=r['doc_id'],
            line_id=r['line_id'], hu_id=r['hu_id'],
            link_type=r['link_type']), checks)

    def _check_balance_shortage(self, org_filter, params, checks):
        bal_cols = self._columns(BALANCE_TABLE)
        if not bal_cols or 'qty_on_hand' not in bal_cols:
            checks['BALANCE_SHORTAGE'] = 'skipped:no_balance_table'
            return []
        sql = """
SELECT a.org_id, a.location_id, a.item_id, a.batch_id,
       a.hu_qty, COALESCE(bal.balance_qty, 0) AS balance_qty
FROM (
    SELECT h.org_id AS org_id, h.location_id AS location_id,
           i.item_id AS item_id, COALESCE(i.batch_id, 0) AS batch_id,
           SUM(i.qty) AS hu_qty
    FROM handling_unit_items i
    JOIN handling_units h ON h.id = i.hu_id
    WHERE i.content_type = 'material' AND h.status = 'sealed'
      AND h.location_id IS NOT NULL%s
    GROUP BY h.org_id, h.location_id, i.item_id, COALESCE(i.batch_id, 0)
) a
LEFT JOIN (
    SELECT b.org_id AS org_id, b.location_id AS location_id,
           b.item_id AS item_id, b.batch_id AS batch_id,
           SUM(b.qty_on_hand) AS balance_qty
    FROM inventory_balances b
    WHERE b.stock_status = 'unrestricted'
    GROUP BY b.org_id, b.location_id, b.item_id, b.batch_id
) bal ON bal.org_id = a.org_id AND bal.location_id = a.location_id
   AND bal.item_id = a.item_id AND bal.batch_id = a.batch_id
WHERE a.hu_qty > COALESCE(bal.balance_qty, 0) + 0.0001
ORDER BY a.org_id, a.location_id""" % org_filter
        return self._scoped_run('BALANCE_SHORTAGE', sql, params, lambda r: _finding(
            'BALANCE_SHORTAGE', SEVERITY_MEDIUM,
            '封箱内容数量超过库位余额',
            org_id=r['org_id'], location_id=r['location_id'],
            item_id=r['item_id'], batch_id=r['batch_id'],
            hu_qty=r['hu_qty'], balance_qty=r['balance_qty']), checks)

    def _check_in_transit(self, org_filter, params, checks):
        sql = """
SELECT h.id AS hu_id, h.hu_no, h.org_id, h.status
FROM handling_units h
WHERE h.status = 'in_transit'%s
ORDER BY h.id""" % org_filter
        return self._scoped_run('IN_TRANSIT_LEGACY', sql, params, lambda r: _finding(
            'IN_TRANSIT_LEGACY', SEVERITY_INFO,
            '历史 in_transit 状态（Phase 2 迁移为在途库位）',
            org_id=r['org_id'], hu_id=r['hu_id'], hu_no=r['hu_no'],
            status=r['status']), checks)


# ----------------------------------------------------------------------
# 只读 CLI：python -m meta.services.hu_consistency_service [--org N] [--json]
# ----------------------------------------------------------------------
def _default_db_path() -> Path:
    import os
    env = os.environ.get('SQLITE_DB_PATH') or os.environ.get('ARCH_DB_PATH')
    if env:
        return Path(env)
    try:
        from meta.core.db_path import get_meta_db_path
        return Path(get_meta_db_path())
    except Exception:  # noqa: BLE001
        return Path(__file__).resolve().parents[1] / 'architecture.db'


class _ReadOnlyDS:
    """最小只读适配器：doctor / CLI 直接复用 sqlite3 连接。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def format_text(result: Dict[str, Any], detail_limit: int = 20) -> str:
    summary = result['summary']
    lines = [
        'HU consistency scan @ %s (org=%s)' % (
            result['generated_at'], result['org_id'] or 'ALL'),
        'total=%s  by_severity=%s' % (
            summary['total'], json.dumps(summary['by_severity'],
                                         ensure_ascii=False)),
        'by_code=%s' % json.dumps(summary['by_code'], ensure_ascii=False),
    ]
    skipped = {k: v for k, v in summary['checks'].items()
               if str(v).startswith('skipped')}
    if skipped:
        lines.append('skipped=%s' % json.dumps(skipped, ensure_ascii=False))
    for item in result['findings'][:detail_limit]:
        lines.append('- [%s][%s] %s hu=%s(%s) doc=%s/%s %s' % (
            item['severity'], item['code'], item['message'],
            item.get('hu_no', ''), item.get('hu_id', ''),
            item.get('doc_type', ''), item.get('doc_id', ''),
            json.dumps({k: v for k, v in item.items()
                        if k not in ('code', 'severity', 'message',
                                     'hu_no', 'hu_id', 'doc_type', 'doc_id')},
                       ensure_ascii=False)))
    if len(result['findings']) > detail_limit:
        lines.append('... %s more' % (len(result['findings']) - detail_limit))
    return '\n'.join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description='HU 五方一致性只读扫描')
    parser.add_argument('--org', type=int, default=0, help='组织 id，0=全部')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    parser.add_argument('--db', help='数据库路径（默认取环境变量/元数据库）')
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else _default_db_path()
    if not db_path.exists():
        print('DB 不存在: %s' % db_path)
        return 2
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        result = HuConsistencyService(_ReadOnlyDS(conn)).scan(args.org or None)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main())