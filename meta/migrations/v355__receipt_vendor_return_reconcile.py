# -*- coding: utf-8 -*-
"""v355 —— 补偿 v227 的采购退货种子（VENDOR_RETURN / RTV / 退货出库规则）。

背景:
  ``platform_check --all`` 报两条 [db] ERROR：
    · receipt types.header.VENDOR_RETURN 缺少头类型行
    · receipt doc_flow.receipt_line_to_return_out_txn 缺少 doc_flow 规则
  v227 已记录为「已执行」，但库内对应行缺失（历史执行时事务未落库）。
  本迁移按 v227 的定义幂等补种，不改结构、不动既有数据。

范围:
  1. type_definitions：RETURN_PO（采购退货单）/ VENDOR_RETURN（采购退货出库单）
  2. number_sequences：RPO / RTV
  3. 类型 → 序列绑定
  4. inventory_transaction_types：RETURN_TO_VENDOR
  5. doc_flow_rule：receipt_line_to_return_out_txn（upsert）

幂等: 全部先查后插 / SKIP；重复执行为 no-op。
"""
import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v355__receipt_vendor_return_reconcile'

TYPE_DEF_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'
TYPES_TABLE = 'inventory_transaction_types'
RULE_TABLE = 'doc_flow_rule'

#: (code, name, scope_bo, level, document_category, description)
NEW_TYPES = (
    ('RETURN_PO', '退货采购单', 'purchase_order', 'header', 'return',
     '采购退货业务单：必须回指原采购订单 / 原收货单（SAP 路线，原 PO 不重开）'),
    ('VENDOR_RETURN', '采购退货出库单', 'receipt', 'header', 'return',
     '采购退货出库事实：复用收货单对象，方向由 document_category=return 决定'),
)

#: (code, name, pattern, date_field, description)
NEW_SEQUENCES = (
    ('RPO', '退货采购单编号', 'RPO-{DATE:yyyymm}-{SEQ:6}', 'order_date',
     '退货采购单取号：RPO-年月-6 位流水'),
    ('RTV', '采购退货出库单编号', 'RTV-{DATE:yyyymm}-{SEQ:6}', 'receipt_date',
     '采购退货出库单取号：RTV-年月-6 位流水'),
)

#: (scope_bo, type_code, sequence_code)
TYPE_SEQUENCE_BINDING = (
    ('purchase_order', 'RETURN_PO', 'RPO'),
    ('receipt', 'VENDOR_RETURN', 'RTV'),
)

#: (code, name, category, direction, affects_on_hand, sort_order, description)
RETURN_OUT = ('RETURN_TO_VENDOR', '退货给供应商出库', 'issue', 'out', 1, 71,
              '采购退货出库形成的库存减少（业务退货，新事实；不等于红字冲销）')

RETURN_RULE = {
    'rule_id': 'receipt_line_to_return_out_txn',
    'source_bo': 'receipt_line',
    'target_bo': 'inventory_transaction',
    'source_qty_field': 'qty_received',
    'target_qty_field': 'qty',
    'pool': 'inventory_return_out',
}

RULE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS doc_flow_rule (
    rule_id          TEXT PRIMARY KEY,
    source_bo        TEXT NOT NULL,
    target_bo        TEXT NOT NULL,
    source_qty_field TEXT NOT NULL DEFAULT 'quantity',
    target_qty_field TEXT NOT NULL DEFAULT '',
    pool             TEXT NOT NULL DEFAULT 'default',
    status           TEXT NOT NULL DEFAULT 'active',
    check_hook       TEXT,
    map_hook         TEXT,
    create_hook      TEXT,
    field_map        TEXT NOT NULL DEFAULT '{}',
    copied_fields    TEXT NOT NULL DEFAULT '[]',
    split_key        TEXT NOT NULL DEFAULT '[]',
    target_line_bo   TEXT NOT NULL DEFAULT '',
    head_fk_field    TEXT NOT NULL DEFAULT '',
    display_fields   TEXT NOT NULL DEFAULT '[]',
    created_at       TEXT,
    updated_at       TEXT
)
"""


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _type_id(conn, scope_bo, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE scope_bo=? AND level=? AND code=?'
        % TYPE_DEF_TABLE, [scope_bo, 'header', code]).fetchone()
    return row[0] if row else None


def _do_types(conn):
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for code, name, scope, level, category, description in NEW_TYPES:
        if _type_id(conn, scope, code):
            print('  - [SKIP] 类型 %s/%s 已存在' % (scope, code))
            continue
        conn.execute(
            'INSERT INTO %s '
            '(code, name, scope_bo, level, document_category, status, description, '
            'created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)' % TYPE_DEF_TABLE,
            [code, name, scope, level, category, 'active', description, now])
        print('  - [NEW] 类型 %s/%s' % (scope, code))


def _do_sequences(conn):
    for code, name, pattern, date_field, description in NEW_SEQUENCES:
        if conn.execute('SELECT id FROM %s WHERE code=?' % SEQ_TABLE, [code]).fetchone():
            print('  - [SKIP] 编号序列 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s '
            '(code, name, pattern, scope_fields, date_field, start_value, '
            ' on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, 1, 'error', NULL, 'active', ?, ?)" % SEQ_TABLE,
            [code, name, pattern, date_field, description,
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')])
        print('  - [NEW] 编号序列 %s' % code)


def _do_bindings(conn):
    for scope, type_code, seq_code in TYPE_SEQUENCE_BINDING:
        type_id = _type_id(conn, scope, type_code)
        seq = conn.execute(
            'SELECT id FROM %s WHERE code=?' % SEQ_TABLE, [seq_code]).fetchone()
        if not type_id or not seq:
            continue
        row = conn.execute(
            'SELECT number_sequence_id FROM %s WHERE id=?' % TYPE_DEF_TABLE,
            [type_id]).fetchone()
        if row and row[0]:
            print('  - [SKIP] 类型 %s 已绑定序列' % type_code)
            continue
        conn.execute('UPDATE %s SET number_sequence_id=? WHERE id=?'
                     % TYPE_DEF_TABLE, [seq[0], type_id])
        print('  - [BIND] 类型 %s → 序列 %s' % (type_code, seq_code))


def _do_inventory_type(conn):
    if not _has_table(conn, TYPES_TABLE):
        print('  - [SKIP] 缺表 %s' % TYPES_TABLE)
        return
    if conn.execute('SELECT id FROM %s WHERE code=?' % TYPES_TABLE,
                    [RETURN_OUT[0]]).fetchone():
        print('  - [SKIP] 移动类型 %s 已存在' % RETURN_OUT[0])
        return
    conn.execute(
        'INSERT INTO %s (code, name, category, direction, affects_on_hand, '
        'status, sort_order, description, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)' % TYPES_TABLE,
        [RETURN_OUT[0], RETURN_OUT[1], RETURN_OUT[2], RETURN_OUT[3],
         RETURN_OUT[4], 'active', RETURN_OUT[5], RETURN_OUT[6],
         datetime.now().strftime('%Y-%m-%d %H:%M:%S')])
    print('  - [NEW] 移动类型 %s' % RETURN_OUT[0])


def _do_rule(conn):
    conn.execute(RULE_TABLE_DDL)
    now = datetime.now().isoformat(timespec='seconds')
    conn.execute(
        """
        INSERT INTO doc_flow_rule
            (rule_id, source_bo, target_bo, source_qty_field,
             target_qty_field, pool, status,
             field_map, split_key, target_line_bo, head_fk_field,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '', '', ?, ?)
        ON CONFLICT(rule_id) DO UPDATE SET
            source_bo=excluded.source_bo,
            target_bo=excluded.target_bo,
            source_qty_field=excluded.source_qty_field,
            target_qty_field=excluded.target_qty_field,
            pool=excluded.pool,
            updated_at=excluded.updated_at
        """,
        [RETURN_RULE['rule_id'], RETURN_RULE['source_bo'],
         RETURN_RULE['target_bo'], RETURN_RULE['source_qty_field'],
         RETURN_RULE['target_qty_field'], RETURN_RULE['pool'], now, now])
    print('  - [OK] upsert 规则 %s' % RETURN_RULE['rule_id'])


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v355] SKIP: database not found: %s' % path)
        return True
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v355] 开始: 补偿采购退货种子')
        conn.execute('BEGIN')
        if not _has_table(conn, TYPE_DEF_TABLE):
            print('[v355] [SKIP] 缺表 %s' % TYPE_DEF_TABLE)
            return True
        _do_types(conn)
        if _has_table(conn, SEQ_TABLE):
            _do_sequences(conn)
            _do_bindings(conn)
        _do_inventory_type(conn)
        _do_rule(conn)
        conn.commit()
        print('[v355] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v355 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _type_id(conn, 'receipt', 'VENDOR_RETURN'):
            print('[v355 verify] FAIL: 缺少类型 receipt/VENDOR_RETURN')
            return False
        if not _has_table(conn, RULE_TABLE) or not conn.execute(
                'SELECT 1 FROM doc_flow_rule WHERE rule_id=?',
                [RETURN_RULE['rule_id']]).fetchone():
            print('[v355 verify] FAIL: 缺少规则 %s' % RETURN_RULE['rule_id'])
            return False
        return True
    finally:
        conn.close()
