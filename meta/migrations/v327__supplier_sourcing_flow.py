# -*- coding: utf-8 -*-
"""v327 - 供应商寻源单据流规则 + 历史边回填

依据: docs/specs/spec-supplier-sourcing-p0-impl-2026-11-21/spec.md §17.3.3 / §18.3.1
      主规格 docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2 §9

口径:
  1. 三条「单据行 → 单据行」attach 规则（与 v231 同表、同字段集）：
       REQ_TO_SOURCING      requisition_line        → supplier_negotiation_line  pool=sourcing
       SOURCING_TO_PO       supplier_negotiation_line → purchase_order_line        pool=po
       SOURCING_TO_CONTRACT supplier_negotiation_line → purchase_contract_line     pool=contract
  2. `supplier_negotiation_line` 不落 `awarded_qty`（P0 决策 3：决策只存响应行），
     故 SOURCING_TO_PO / SOURCING_TO_CONTRACT 的 source_qty_field 取 `qty`；
     「已转 PO / 已转合同」数量由 v_doc_flow_consumed_qty 的 po / contract 池读取，
     调用方以本次授标量作为边数量。
  3. 回填按唯一索引 uq_doc_flow_idem（7 元组）INSERT OR IGNORE，重复执行零新增。
  4. 规则 upsert 只覆盖声明字段，不覆盖 status（运行态由 set_rule_status 管理）。
"""

import os
import sqlite3
import uuid
from datetime import datetime

MIGRATION_NAME = 'v327__supplier_sourcing_flow'

RULE_TABLE = 'doc_flow_rule'
EDGE_TABLE = 'doc_flow_edges'
PARAM_TABLE = 'control_parameter_defs'

RULES = (
    {
        'rule_id': 'REQ_TO_SOURCING',
        'source_bo': 'requisition_line',
        'target_bo': 'supplier_negotiation_line',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'sourcing',
    },
    {
        'rule_id': 'SOURCING_TO_PO',
        'source_bo': 'supplier_negotiation_line',
        'target_bo': 'purchase_order_line',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'po',
    },
    {
        'rule_id': 'SOURCING_TO_CONTRACT',
        'source_bo': 'supplier_negotiation_line',
        'target_bo': 'purchase_contract_line',
        'source_qty_field': 'qty',
        'target_qty_field': 'contract_qty',
        'pool': 'contract',
    },
)

#: (code, name, domain, value_type, target_bo, default_value, description)
PARAMS = (
    ('supplier_sourcing.allow_expired_award',
     '允许授标过期报价',
     'procurement', 'bool', 'supplier_negotiation', '0',
     '授标时是否允许选择已过有效期的报价（默认 0 拒绝）'),
    ('supplier_sourcing.fx_rate_type',
     '寻源折算汇率类型',
     'procurement', 'string', 'supplier_negotiation', 'spot',
     '多币种比价折算到谈判币时使用的汇率类型'),
)


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------

def _table_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _do_rules(conn):
    if not _table_exists(conn, RULE_TABLE):
        print('  - [SKIP] 表 doc_flow_rule 不存在，跳过规则种子')
        return
    now = datetime.now().isoformat(timespec='seconds')
    for rule in RULES:
        conn.execute(
            """
            INSERT INTO doc_flow_rule
                (rule_id, source_bo, target_bo, source_qty_field,
                 target_qty_field, pool, copied_fields, status,
                 field_map, split_key, target_line_bo, head_fk_field,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, '[]', 'active', '{}', '[]', '', '', ?, ?)
            ON CONFLICT(rule_id) DO UPDATE SET
                source_bo=excluded.source_bo,
                target_bo=excluded.target_bo,
                source_qty_field=excluded.source_qty_field,
                target_qty_field=excluded.target_qty_field,
                pool=excluded.pool,
                updated_at=excluded.updated_at
            """,
            [rule['rule_id'], rule['source_bo'], rule['target_bo'],
             rule['source_qty_field'], rule['target_qty_field'], rule['pool'],
             now, now],
        )
        print('  + [OK] upsert 规则 %s' % rule['rule_id'])


def _do_params(conn):
    if not _table_exists(conn, PARAM_TABLE):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    for code, name, domain, value_type, target_bo, default, desc in PARAMS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PARAM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 参数 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            ' default_value, description, status, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', datetime('now'))"
            % PARAM_TABLE,
            (code, name, domain, value_type, target_bo, default, desc))
        print('  + [NEW] 参数 %s' % code)


# ---------------------------------------------------------------------------
# 历史边回填
# ---------------------------------------------------------------------------

def _backfill(conn, rule_id, source_bo, target_bo, query, now):
    """按给定查询批量 INSERT OR IGNORE；返回新增条数。"""
    rows = conn.execute(query).fetchall()
    inserted = 0
    for source_id, target_id, quantity in rows:
        if source_id in (None, '') or target_id in (None, ''):
            continue
        try:
            qty = float(quantity or 0)
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        cur = conn.execute(
            'INSERT OR IGNORE INTO doc_flow_edges '
            '(id, source_bo, source_id, source_item, target_bo, target_id, '
            ' target_item, quantity, amount, currency, unit, quantity_sign, '
            ' rule_id, derived_at, derived_by, status, pool, '
            ' source_instance_id, target_instance_id, derive_key, '
            ' edge_kind, reverses_edge_id) '
            "VALUES (?, ?, ?, '', ?, ?, '', ?, 0, '', '', 'normal', ?, ?, "
            " 'v327_backfill', 'active', ?, '', '', '', 'normal', '')",
            [uuid.uuid4().hex, source_bo, str(source_id), target_bo,
             str(target_id), qty, rule_id, now, _pool(rule_id)])
        inserted += cur.rowcount if cur.rowcount > 0 else 0
    print('  + [OK] 回填 %s：新增 %d 条' % (rule_id, inserted))
    return inserted


def _pool(rule_id):
    for rule in RULES:
        if rule['rule_id'] == rule_id:
            return rule['pool']
    return 'default'


def _do_backfill(conn):
    """历史数据回填；边表或源表缺失时逐项降级跳过。"""
    if not _table_exists(conn, EDGE_TABLE):
        print('  - [SKIP] 表 doc_flow_edges 不存在，跳过历史回填')
        return
    now = datetime.now().isoformat(timespec='seconds')

    if _table_exists(conn, 'supplier_negotiation_lines'):
        _backfill(
            conn, 'REQ_TO_SOURCING', 'requisition_line',
            'supplier_negotiation_line',
            'SELECT l.requisition_line_id, l.id, l.qty '
            '  FROM supplier_negotiation_lines l '
            ' WHERE l.requisition_line_id IS NOT NULL',
            now)
    else:
        print('  - [SKIP] supplier_negotiation_lines 不存在，跳过 REQ_TO_SOURCING 回填')

    if (_table_exists(conn, 'purchase_order_lines')
            and _table_exists(conn, 'supplier_response_lines')):
        _backfill(
            conn, 'SOURCING_TO_PO', 'supplier_negotiation_line',
            'purchase_order_line',
            'SELECT sl.negotiation_line_id, pol.id, pol.qty '
            '  FROM purchase_order_lines pol '
            '  JOIN supplier_response_lines sl '
            '    ON sl.id = pol.source_quotation_line_id '
            ' WHERE sl.negotiation_line_id IS NOT NULL',
            now)
    else:
        print('  - [SKIP] PO / 响应行表不存在，跳过 SOURCING_TO_PO 回填')

    if _table_exists(conn, 'purchase_contract_lines'):
        cols = _columns(conn, 'purchase_contract_lines')
        if 'source_response_line_id' in cols and _table_exists(
                conn, 'supplier_response_lines'):
            _backfill(
                conn, 'SOURCING_TO_CONTRACT', 'supplier_negotiation_line',
                'purchase_contract_line',
                'SELECT sl.negotiation_line_id, pcl.id, pcl.contract_qty '
                '  FROM purchase_contract_lines pcl '
                '  JOIN supplier_response_lines sl '
                '    ON sl.id = pcl.source_response_line_id '
                ' WHERE sl.negotiation_line_id IS NOT NULL',
                now)
        else:
            print('  - [SKIP] purchase_contract_lines.source_response_line_id '
                  '未落地（v326），跳过 SOURCING_TO_CONTRACT 回填')
    else:
        print('  - [SKIP] purchase_contract_lines 不存在，跳过合同回填')


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def migrate(db_path, skip_backup=False):
    print('[v327] 供应商寻源单据流规则 + 历史边回填')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        _do_rules(conn)
        _do_params(conn)
        _do_backfill(conn)
        conn.commit()
        print('[v327] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        checks = {
            'rule_table': _table_exists(conn, RULE_TABLE),
            'edge_table': _table_exists(conn, EDGE_TABLE),
        }
        active = 0
        if checks['rule_table']:
            placeholders = ','.join('?' * len(RULES))
            rows = conn.execute(
                'SELECT rule_id, status FROM doc_flow_rule '
                'WHERE rule_id IN (%s)' % placeholders,
                [rule['rule_id'] for rule in RULES]).fetchall()
            active = sum(1 for row in rows if row[1] == 'active')
        checks['rules_active'] = active == len(RULES)
        edge_counts = {}
        if checks['edge_table']:
            for rule in RULES:
                row = conn.execute(
                    'SELECT COUNT(1) FROM doc_flow_edges WHERE rule_id = ?',
                    (rule['rule_id'],)).fetchone()
                edge_counts[rule['rule_id']] = int(row[0] if row else 0)
        checks['edge_counts'] = edge_counts
        return {'ok': all(v for k, v in checks.items()
                          if k in ('rule_table', 'edge_table', 'rules_active')),
                'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    """回滚：只删规则声明与参数；边表为 append-only 事实，不删历史边。"""
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        if _table_exists(conn, RULE_TABLE):
            conn.executemany(
                'DELETE FROM doc_flow_rule WHERE rule_id = ?',
                [[rule['rule_id']] for rule in RULES])
        if _table_exists(conn, PARAM_TABLE):
            conn.executemany(
                'DELETE FROM %s WHERE code = ?' % PARAM_TABLE,
                [[param[0]] for param in PARAMS])
        conn.commit()
        print('[v327 rollback] 已删除规则与参数（历史边保留）')
        return True
    finally:
        conn.close()
