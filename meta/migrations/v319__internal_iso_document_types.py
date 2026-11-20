# -*- coding: utf-8 -*-
"""[v319 2026-11-20] 跨法人内部购销 P2-2：单据类型 / 编号 / 系统参数。

依据:
  docs/specs/spec-intercompany-iso-so-po-2026-11-20.md v1.7 §5（T8 / D11）
  docs/specs/spec-internal-trade-ssot-2026-11-19.md v1.8 D11 / D15
  docs/specs/spec-intercompany-iso-p2-2026-11-20/tasks.md T-2-6

范围（只补数据，不改表结构）:
  1. type_definitions 两条头类型：
       INTERNAL_PO（scope_bo=purchase_order, level=header）
       INTERNAL_SO（scope_bo=sales_order,   level=header）
     只承载编号 / 审批 / 权限 / 打印；「是否内部」仍由卖方 party.source='org'
     + 法人上溯判定（D11），不落字段。
  2. number_sequences 两条并回填 number_sequence_id：
       PO_INT  IPO-{DATE:yyyymm}-{SEQ:6}
       SO_INT  ISO-{DATE:yyyymm}-{SEQ:6}
  3. control_parameter_defs：iso_title_transfer_point
       enum / 默认 departure / 仅 departure|arrival（D15）。
     配在系统参数而非单据类型：type_definitions 无扩展属性列。

幂等:
  类型按 (scope_bo, level, code) 查；序列按 code 查；参数按 code 查。
  已存在则刷新元数据并打印 [SKIP]，不重置业务状态。

回滚:
  解除类型上的序列绑定并删两条序列；删参数定义；类型行保留（可能已被单据引用）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v319__internal_iso_document_types'

TYPES_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'
PARAM_TABLE = 'control_parameter_defs'

#: (scope_bo, code, name, document_category, default_line_type_code, description)
HEADER_TYPES = (
    ('purchase_order', 'INTERNAL_PO', '内部采购订单', 'standard', 'PO_GOODS',
     '跨法人内部购销：买方下达给集团内卖方组织的采购订单'),
    ('sales_order', 'INTERNAL_SO', '内部销售订单', 'standard', 'STD',
     '跨法人内部购销：由内部采购订单派生的销售订单（头 1:1 + 行 1:1）'),
)

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCES = (
    ('PO_INT', '内部采购订单编号', 'IPO-{DATE:yyyymm}-{SEQ:6}', 'order_date', 1,
     'error', '内部采购订单取号：IPO-年月-6 位流水，按月复位'),
    ('SO_INT', '内部销售订单编号', 'ISO-{DATE:yyyymm}-{SEQ:6}', 'order_date', 1,
     'error', '内部销售订单取号：ISO-年月-6 位流水，按月复位'),
)

#: (type_code, sequence_code)
TYPE_SEQUENCE_BINDINGS = (
    ('INTERNAL_PO', 'PO_INT'),
    ('INTERNAL_SO', 'SO_INT'),
)

#: (code, name, domain, value_type, target_bo, default_value, description)
PARAM = (
    'iso_title_transfer_point',
    '内部购销所有权转移时点',
    'procurement',
    'enum',
    'delivery',
    'departure',
    'ISO 履约单落 delivery.title_transfer_point：departure = 发货即转移，'
    'arrival = 收货即转移；仅这两值，不开放 pickup / acceptance',
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _type_id(conn: sqlite3.Connection, scope_bo: str, code: str):
    row = conn.execute(
        "SELECT id FROM %s WHERE scope_bo=? AND level='header' AND code=?"
        % TYPES_TABLE, (scope_bo, code)).fetchone()
    return row[0] if row else None


def _line_type_id(conn: sqlite3.Connection, scope_bo: str, code: str):
    row = conn.execute(
        "SELECT id FROM %s WHERE scope_bo=? AND level='line' AND code=?"
        % TYPES_TABLE, (scope_bo, code)).fetchone()
    return row[0] if row else None


def _sequence_id(conn: sqlite3.Connection, code: str):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % SEQ_TABLE, (code,)).fetchone()
    return row[0] if row else None


def _do_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TYPES_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TYPES_TABLE)
        return
    for scope_bo, code, name, category, line_code, desc in HEADER_TYPES:
        type_id = _type_id(conn, scope_bo, code)
        if type_id:
            conn.execute(
                'UPDATE %s SET name=?, document_category=?, status=?, '
                'description=? WHERE id=?' % TYPES_TABLE,
                (name, category, 'active', desc, type_id))
            print('  - [SKIP] 类型 %s/%s 已存在（id=%s）'
                  % (scope_bo, code, type_id))
        else:
            conn.execute(
                'INSERT INTO %s (code, name, scope_bo, level, document_category, '
                ' status, description, created_at) '
                "VALUES (?, ?, ?, 'header', ?, 'active', ?, datetime('now'))"
                % TYPES_TABLE,
                (code, name, scope_bo, category, desc))
            type_id = _type_id(conn, scope_bo, code)
            print('  - [NEW] 类型 %s/%s（id=%s）' % (scope_bo, code, type_id))

        # 默认行类型：平台既有行类型，不新造
        line_type_id = _line_type_id(conn, scope_bo, line_code)
        if line_type_id and type_id:
            conn.execute(
                'UPDATE %s SET default_type_id=? WHERE id=?' % TYPES_TABLE,
                (line_type_id, type_id))


def _do_sequences(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, SEQ_TABLE):
        print('  - [SKIP] 表 %s 不存在' % SEQ_TABLE)
        return
    for code, name, pattern, date_field, start_value, on_exhaust, desc in SEQUENCES:
        if _sequence_id(conn, code):
            conn.execute(
                'UPDATE %s SET name=?, pattern=?, date_field=?, start_value=?, '
                'on_exhaust=?, status=?, description=? WHERE code=?'
                % SEQ_TABLE,
                (name, pattern, date_field, start_value, on_exhaust, 'active',
                 desc, code))
            print('  - [SKIP] 序列 %s 已存在（刷新元数据）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))"
            % SEQ_TABLE,
            (code, name, pattern, date_field, start_value, on_exhaust, desc))
        print('  - [NEW] 序列 %s' % code)


def _do_bindings(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, TYPES_TABLE) and _table_exists(conn, SEQ_TABLE)):
        return
    for type_code, seq_code in TYPE_SEQUENCE_BINDINGS:
        row = conn.execute(
            "SELECT id FROM %s WHERE level='header' AND code=?" % TYPES_TABLE,
            (type_code,)).fetchone()
        seq_id = _sequence_id(conn, seq_code)
        if not row or not seq_id:
            print('  - [SKIP] 绑定 %s → %s：类型或序列缺失'
                  % (type_code, seq_code))
            continue
        conn.execute(
            'UPDATE %s SET number_sequence_id=? WHERE id=?' % TYPES_TABLE,
            (seq_id, row[0]))
        print('  - [BIND] %s → %s' % (type_code, seq_code))


def _do_param(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PARAM_TABLE):
        print('  - [SKIP] 表 %s 不存在' % PARAM_TABLE)
        return
    code, name, domain, value_type, target_bo, default_value, desc = PARAM
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % PARAM_TABLE, (code,)).fetchone()
    if row:
        conn.execute(
            'UPDATE %s SET name=?, domain=?, value_type=?, target_bo=?, '
            'default_value=?, status=?, description=? WHERE id=?'
            % PARAM_TABLE,
            (name, domain, value_type, target_bo, default_value, 'active', desc,
             row[0]))
        print('  - [SKIP] 参数 %s 已存在（刷新元数据）' % code)
        return
    conn.execute(
        'INSERT INTO %s (code, name, domain, value_type, target_bo, '
        ' default_value, status, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))" % PARAM_TABLE,
        (code, name, domain, value_type, target_bo, default_value, desc))
    print('  - [NEW] 参数 %s=%s' % (code, default_value))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v319] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v319] 开始: 内部购销单据类型 / 编号 / 参数')
        _do_types(conn)
        _do_sequences(conn)
        _do_bindings(conn)
        _do_param(conn)
        conn.commit()
        print('[v319] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v319] 失败: %s' % e)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        return {'ok': False, 'error': 'DB 不存在: %s' % db_path}
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TYPES_TABLE):
            return {'ok': False, 'error': '缺表 %s' % TYPES_TABLE}
        for scope_bo, code, _name, _category, _line_code, _desc in HEADER_TYPES:
            if not _type_id(conn, scope_bo, code):
                return {'ok': False, 'error': '缺类型 %s/%s' % (scope_bo, code)}
        if not _table_exists(conn, SEQ_TABLE):
            return {'ok': False, 'error': '缺表 %s' % SEQ_TABLE}
        for code, *_rest in SEQUENCES:
            if not _sequence_id(conn, code):
                return {'ok': False, 'error': '缺编号序列 %s' % code}
        for type_code, seq_code in TYPE_SEQUENCE_BINDINGS:
            row = conn.execute(
                "SELECT number_sequence_id FROM %s WHERE level='header' "
                'AND code=?' % TYPES_TABLE, (type_code,)).fetchone()
            if not row or row[0] != _sequence_id(conn, seq_code):
                return {'ok': False,
                        'error': '类型 %s 未绑定序列 %s' % (type_code, seq_code)}
        if not _table_exists(conn, PARAM_TABLE):
            return {'ok': False, 'error': '缺表 %s' % PARAM_TABLE}
        row = conn.execute(
            'SELECT default_value FROM %s WHERE code=?' % PARAM_TABLE,
            (PARAM[0],)).fetchone()
        if not row:
            return {'ok': False, 'error': '缺参数 %s' % PARAM[0]}
        if str(row[0]) != PARAM[5]:
            return {'ok': False, 'error': '参数默认值不符: %s' % (row[0],)}
        return {'ok': True, 'error': None}
    finally:
        conn.close()


def rollback(db_path: Path) -> None:
    db_path = Path(db_path)
    if not db_path.exists():
        return
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, TYPES_TABLE):
            conn.execute(
                "UPDATE %s SET number_sequence_id=NULL WHERE level='header' "
                'AND code IN (?, ?)' % TYPES_TABLE,
                ('INTERNAL_PO', 'INTERNAL_SO'))
        if _table_exists(conn, SEQ_TABLE):
            conn.execute(
                'DELETE FROM %s WHERE code IN (?, ?)' % SEQ_TABLE,
                ('PO_INT', 'SO_INT'))
        if _table_exists(conn, PARAM_TABLE):
            conn.execute(
                'DELETE FROM %s WHERE code=?' % PARAM_TABLE, (PARAM[0],))
        conn.commit()
        print('[v319] 回滚完成（类型行保留）')
    except Exception as e:
        conn.rollback()
        print('[v319] 回滚失败: %s' % e)
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    from meta.core.db_path import get_meta_db_path
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else get_meta_db_path()
    print('DB: %s' % target)
    print('migrate -> %s' % migrate(target))
    print('verify  -> %s' % verify(target))
