"""v304: 销售退货收货复用 receipt（reverse_policy 中期方案）。

依据: docs/specs/spec-sales-return-receipt-2026-11-18.md §6

变更:
  1. type_definitions 新增 RCV_SALES_RETURN（scope_bo=receipt / level=header /
     document_category=standard）；
  2. number_sequences 新增 SRR，并绑定上述类型；
  3. control_parameter_defs 新增 sales_return_receipt_mode（默认 shipment = 现状）；
  4. sales_order_lines 新增 return_reason（TEXT NULL，幂等）；
  5. 不修改 shipment_line_to_return_in_txn 规则状态（是否过账由控制参数在服务层决定）。

执行: migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCOPE_BO = 'receipt'

#: (code, name, scope_bo, level, document_category, description)
TYPE = (
    'RCV_SALES_RETURN', '销售退货收货', SCOPE_BO, 'header', 'standard',
    '销售退货收货单类型（来源 sales_return，方向由 reverse_policy 声明）',
)

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCE = (
    'SRR', '销售退货收货编号', 'SRR-{DATE:yyyymm}-{SEQ:6}', 'receipt_date', 1,
    'error', '销售退货收货取号：SRR-年月-6 位流水，按月复位',
)

#: (code, name, value_type, default_value, description)
PARAM = (
    'sales_return_receipt_mode', '销售退货收货模式', 'string', 'shipment',
    'shipment=发运确认即入库（现状）；receipt=仓库收货单入库（reverse_policy）',
)

LINE_TABLE = 'sales_order_lines'
LINE_COLUMN = ('return_reason', 'TEXT NULL')


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return bool(row)


def _columns(conn: sqlite3.Connection, table: str):
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _do_type(conn: sqlite3.Connection):
    if not _table_exists(conn, 'type_definitions'):
        print('  - type_definitions 表不存在, 跳过类型种子')
        return None
    code, name, scope, level, category, desc = TYPE
    row = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
        (scope, level, code)).fetchone()
    if row:
        print(f'  - [SKIP] 类型 {scope}/{level}/{code} 已存在 (id={row[0]})')
        return int(row[0])
    cur = conn.execute(
        'INSERT INTO type_definitions '
        '(code, name, scope_bo, level, document_category, status, description, '
        ' created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(\'now\'))',
        (code, name, scope, level, category, 'active', desc))
    print(f'  - [NEW] 类型 {scope}/{level}/{code} (id={cur.lastrowid})')
    return int(cur.lastrowid)


def _do_sequence(conn: sqlite3.Connection):
    if not _table_exists(conn, 'number_sequences'):
        print('  - number_sequences 表不存在, 跳过编号序列种子')
        return None
    code = SEQUENCE[0]
    row = conn.execute('SELECT id FROM number_sequences WHERE code=?', (code,)).fetchone()
    if row:
        print(f'  - [SKIP] 编号序列 {code} 已存在 (id={row[0]})')
        return int(row[0])
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (code, SEQUENCE[1], SEQUENCE[2], SEQUENCE[3], SEQUENCE[4], SEQUENCE[5], SEQUENCE[6]))
    print(f'  - [NEW] 编号序列 {code} (id={cur.lastrowid})')
    return int(cur.lastrowid)


def _bind_type(conn: sqlite3.Connection, type_id, sequence_id) -> None:
    if not type_id or not sequence_id or not _table_exists(conn, 'type_definitions'):
        return
    row = conn.execute(
        'SELECT number_sequence_id FROM type_definitions WHERE id=?', (type_id,)).fetchone()
    if row and row[0] == sequence_id:
        print(f'  - [SKIP] 类型 {TYPE[0]} 已绑定编号序列 {SEQUENCE[0]}')
        return
    conn.execute(
        'UPDATE type_definitions SET number_sequence_id=? WHERE id=?', (sequence_id, type_id))
    print(f'  - [BIND] 类型 {TYPE[0]} → 编号序列 {SEQUENCE[0]}')


def _do_param(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        print('  - control_parameter_defs 不存在, 跳过参数种子')
        return
    code, name, value_type, default_value, desc = PARAM
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code=?', (code,)).fetchone()
    if row:
        # 已存在时只对齐元数据，不改运行值（避免覆盖已切换的 receipt 模式）
        conn.execute(
            'UPDATE control_parameter_defs SET name=?, value_type=?, target_bo=?, '
            'description=?, status=? WHERE id=?',
            (name, value_type, SCOPE_BO, desc, 'active', row[0]))
        print(f'  - [SKIP] 参数 {code} 已存在 (id={row[0]})，保留运行值')
        return
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, target_bo, default_value, status, '
        ' description, created_at) '
        "VALUES (?, ?, 'sales', ?, ?, ?, 'active', ?, datetime('now'))",
        (code, name, value_type, SCOPE_BO, default_value, desc))
    print(f'  - [NEW] 参数 {code}')


def _do_line_column(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, LINE_TABLE):
        print(f'  - {LINE_TABLE} 表不存在, 跳过 return_reason 列')
        return
    name, ddl = LINE_COLUMN
    if name in _columns(conn, LINE_TABLE):
        print(f'  - [SKIP] {LINE_TABLE}.{name} 已存在')
        return
    conn.execute(f'ALTER TABLE {LINE_TABLE} ADD COLUMN {name} {ddl}')
    print(f'  - [NEW] {LINE_TABLE}.{name}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print(f'[v304] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v304] 开始: 销售退货收货（reverse_policy）')
        type_id = _do_type(conn)
        sequence_id = _do_sequence(conn)
        _bind_type(conn, type_id, sequence_id)
        _do_param(conn)
        _do_line_column(conn)
        conn.commit()
        print('[v304] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print(f'[v304] 失败: {exc}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v304 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        row = conn.execute(
            'SELECT document_category FROM type_definitions '
            'WHERE scope_bo=? AND level=? AND code=?',
            (TYPE[2], TYPE[3], TYPE[0])).fetchone()
        if not row or row[0] != TYPE[4]:
            print(f'[v304 verify] FAIL: 类型 {TYPE[0]} 缺失或类别不是 {TYPE[4]}')
            ok = False
        if not conn.execute(
                'SELECT 1 FROM number_sequences WHERE code=?', (SEQUENCE[0],)).fetchone():
            print(f'[v304 verify] FAIL: 编号序列 {SEQUENCE[0]} 缺失')
            ok = False
        row = conn.execute(
            'SELECT default_value FROM control_parameter_defs WHERE code=?',
            (PARAM[0],)).fetchone()
        if not row or str(row[0]) != 'shipment':
            print(f'[v304 verify] FAIL: 参数 {PARAM[0]} 缺失或默认值不是 shipment')
            ok = False
        if not _table_exists(conn, LINE_TABLE) or LINE_COLUMN[0] not in _columns(conn, LINE_TABLE):
            print(f'[v304 verify] FAIL: 缺列 {LINE_TABLE}.{LINE_COLUMN[0]}')
            ok = False
        if ok:
            print('[v304 verify] PASS')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print(f'[v304 rollback] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v304 rollback] 回退销售退货收货迁移')
        # 参数默认值回到现状；不删除定义
        if _table_exists(conn, 'control_parameter_defs'):
            conn.execute(
                'UPDATE control_parameter_defs SET default_value=? WHERE code=?',
                (PARAM[3], PARAM[0]))
        # 类型若无单据引用则解绑并删除
        row = conn.execute(
            'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
            (TYPE[2], TYPE[3], TYPE[0])).fetchone()
        if row:
            type_id = row[0]
            used = 0
            if _table_exists(conn, 'receipts'):
                used = conn.execute(
                    'SELECT COUNT(1) FROM receipts WHERE document_type_id=?',
                    (type_id,)).fetchone()[0]
            if used:
                print(f'  - [KEEP] 类型 {TYPE[0]} 仍被 {used} 张收货单引用，保留')
            else:
                conn.execute(
                    'UPDATE type_definitions SET number_sequence_id=NULL WHERE id=?', (type_id,))
                conn.execute('DELETE FROM type_definitions WHERE id=?', (type_id,))
                print(f'  - [DROP] 类型 {TYPE[0]}')
        seq_row = conn.execute(
            'SELECT id FROM number_sequences WHERE code=?', (SEQUENCE[0],)).fetchone()
        if seq_row:
            conn.execute('DELETE FROM number_sequences WHERE id=?', (seq_row[0],))
            print(f'  - [DROP] 编号序列 {SEQUENCE[0]}')
        # SQLite 删列风险高：只清值，不删列
        if _table_exists(conn, LINE_TABLE) and LINE_COLUMN[0] in _columns(conn, LINE_TABLE):
            conn.execute(f'UPDATE {LINE_TABLE} SET {LINE_COLUMN[0]}=NULL')
            print(f'  - [CLEAR] {LINE_TABLE}.{LINE_COLUMN[0]}（保留列）')
        conn.commit()
        print('[v304 rollback] 完成')
        return True
    except Exception as exc:
        conn.rollback()
        print(f'[v304 rollback] 失败: {exc}')
        raise
    finally:
        conn.close()
