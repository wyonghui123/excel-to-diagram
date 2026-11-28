# -*- coding: utf-8 -*-
"""v396 —— 工序委外主数据 / 取价链种子

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §15.7 / §15.8 / §16.6

范围（全部幂等，按 code 查找；已存在则刷新元数据不重复插入）:
  1. `item_groups`     1 条：委外加工费（SUBCONTRACT_FEE，费用性质 EXPENSE）
  2. `key_schemas`     1 条：SC_OS_KEYS（supplier_party_id + item_id + defect_type）
  3. `lookup_sequences` 1 条：LK_SUBCONTRACT（单槽位 → SC_OS_KEYS）
  4. `rate_types`      2 条：subcontract_processing_fee / subcontract_rework_fee
  5. `type_definitions` 1 条：purchase_order / line / PO_SUBCONTRACT
     （D-PO-16 已在 v177 播种；已有 line_category='subcontract' 的行则跳过）

口径:
  - `rate_types.rate_source` DDL CHECK 只允许 rate_record / external_quote / formula，
    spec §15.7 原写 manual 为笔误，固定取 `rate_record`（单/批量手工覆盖由
    `manual_allowed=1` 表达）。
  - 查找序列是 rate_type → key_schema 的唯一通道（pricing_service 按
    `lookup_sequence_id` 取 steps），故随 spec 的「价目表取价链」一并播种。
  - 不播种 rate_table / rate_record：委外价目表按供应商维护，属业务数据。

回滚: 仅当种子未被业务数据引用时删除；被引用则返回 False 并保留。
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v396__subcontract_seed'

TENANT_DEFAULT = 1
ITEM_GROUP_TABLE = 'item_groups'
KEY_SCHEMA_TABLE = 'key_schemas'
SEQUENCE_TABLE = 'lookup_sequences'
RATE_TYPE_TABLE = 'rate_types'
TYPES_TABLE = 'type_definitions'

ITEM_GROUP_CODE = 'SUBCONTRACT_FEE'
ITEM_GROUP_NAME = '委外加工费'
ITEM_GROUP_DESC = '工序委外加工费物料分组（加工费物料：item_type=service, valuation_relevant=false）'

KEY_SCHEMA_CODE = 'SC_OS_KEYS'
KEY_SCHEMA_NAME = '委外加工费匹配键'
KEY_SCHEMA_FIELDS = ['supplier_party_id', 'item_id', 'defect_type']
KEY_SCHEMA_DESC = '按供应商 + 加工费物料 + 缺陷档位(good/process_defect/material_defect)匹配加工费'

SEQUENCE_CODE = 'LK_SUBCONTRACT'
SEQUENCE_NAME = '委外加工费查找序列'
SEQUENCE_DESC = '首槽位按 供应商 × 物料 × 缺陷档位 查委外价目行'

#: (code, name, description)
RATE_TYPES = (
    ('subcontract_processing_fee', '委外加工费',
     '工序委外加工费：取价目行单价，缺陷档位未命中回落 good'),
    ('subcontract_rework_fee', '委外返工费',
     '返工委外加工费：默认 0，存在返工价目行时按价目行计价'),
)

TYPE_SCOPE_BO = 'purchase_order'
TYPE_CODE = 'PO_SUBCONTRACT'
TYPE_NAME = '委外加工行'
TYPE_LINE_CATEGORY = 'subcontract'
TYPE_DESC = '委外加工费行（组件发料由 component_issue_required 表达）'


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone())


def _id_by_code(conn: sqlite3.Connection, table: str, code: str):
    row = conn.execute('SELECT id FROM %s WHERE code=?' % table, (code,)).fetchone()
    return row[0] if row else None


def _do_item_group(conn: sqlite3.Connection, now: str) -> None:
    if not _table_exists(conn, ITEM_GROUP_TABLE):
        print('  - [SKIP] 表 %s 不存在' % ITEM_GROUP_TABLE)
        return
    row = conn.execute(
        'SELECT id FROM %s WHERE tenant_id=? AND code=?' % ITEM_GROUP_TABLE,
        (TENANT_DEFAULT, ITEM_GROUP_CODE)).fetchone()
    if row:
        conn.execute(
            'UPDATE %s SET name=?, status=?, default_charge_basis=?, description=? '
            'WHERE id=?' % ITEM_GROUP_TABLE,
            (ITEM_GROUP_NAME, 'active', 'EXPENSE', ITEM_GROUP_DESC, row[0]))
        print('  - [SKIP] 物料分组 %s 已存在（刷新）' % ITEM_GROUP_CODE)
        return
    conn.execute(
        'INSERT INTO %s (code, name, status, default_charge_basis, description, '
        ' created_at, tenant_id) '
        "VALUES (?, ?, 'active', 'EXPENSE', ?, ?, ?)" % ITEM_GROUP_TABLE,
        (ITEM_GROUP_CODE, ITEM_GROUP_NAME, ITEM_GROUP_DESC, now, TENANT_DEFAULT))
    print('  + [NEW] 物料分组 %s' % ITEM_GROUP_CODE)


def _do_key_schema(conn: sqlite3.Connection, now: str) -> None:
    if not _table_exists(conn, KEY_SCHEMA_TABLE):
        print('  - [SKIP] 表 %s 不存在' % KEY_SCHEMA_TABLE)
        return
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % KEY_SCHEMA_TABLE, (KEY_SCHEMA_CODE,)
    ).fetchone()
    payload = json.dumps(KEY_SCHEMA_FIELDS)
    if row:
        conn.execute(
            'UPDATE %s SET name=?, key_fields=?, description=?, updated_at=? '
            'WHERE id=?' % KEY_SCHEMA_TABLE,
            (KEY_SCHEMA_NAME, payload, KEY_SCHEMA_DESC, now, row[0]))
        print('  - [SKIP] key_schema %s 已存在（刷新）' % KEY_SCHEMA_CODE)
        return
    conn.execute(
        'INSERT INTO %s (code, name, key_fields, description, created_at, '
        ' updated_at) VALUES (?, ?, ?, ?, ?, ?)' % KEY_SCHEMA_TABLE,
        (KEY_SCHEMA_CODE, KEY_SCHEMA_NAME, payload, KEY_SCHEMA_DESC, now, now))
    print('  + [NEW] key_schema %s' % KEY_SCHEMA_CODE)


def _do_lookup_sequence(conn: sqlite3.Connection, now: str) -> None:
    if not (_table_exists(conn, SEQUENCE_TABLE) and _table_exists(conn, KEY_SCHEMA_TABLE)):
        print('  - [SKIP] 表 %s 或 %s 不存在'
              % (SEQUENCE_TABLE, KEY_SCHEMA_TABLE))
        return
    key_schema_id = _id_by_code(conn, KEY_SCHEMA_TABLE, KEY_SCHEMA_CODE)
    if not key_schema_id:
        print('  - [SKIP] 缺 key_schema %s，跳过查找序列' % KEY_SCHEMA_CODE)
        return
    steps = json.dumps([{'seq': 1, 'key_schema_id': key_schema_id}])
    row = conn.execute(
        'SELECT id FROM %s WHERE tenant_id=? AND code=?' % SEQUENCE_TABLE,
        (TENANT_DEFAULT, SEQUENCE_CODE)).fetchone()
    if row:
        conn.execute(
            'UPDATE %s SET name=?, steps=?, description=?, updated_at=? WHERE id=?'
            % SEQUENCE_TABLE,
            (SEQUENCE_NAME, steps, SEQUENCE_DESC, now, row[0]))
        print('  - [SKIP] lookup_sequence %s 已存在（刷新）' % SEQUENCE_CODE)
        return
    conn.execute(
        'INSERT INTO %s (code, name, steps, description, created_at, updated_at, '
        ' tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)' % SEQUENCE_TABLE,
        (SEQUENCE_CODE, SEQUENCE_NAME, steps, SEQUENCE_DESC, now, now,
         TENANT_DEFAULT))
    print('  + [NEW] lookup_sequence %s' % SEQUENCE_CODE)


def _do_rate_types(conn: sqlite3.Connection, now: str) -> None:
    if not _table_exists(conn, RATE_TYPE_TABLE):
        print('  - [SKIP] 表 %s 不存在' % RATE_TYPE_TABLE)
        return
    sequence_id = _id_by_code(conn, SEQUENCE_TABLE, SEQUENCE_CODE) \
        if _table_exists(conn, SEQUENCE_TABLE) else None
    for code, name, desc in RATE_TYPES:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % RATE_TYPE_TABLE,
            (TENANT_DEFAULT, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, rate_class=?, calc_type=?, rate_source=?, '
                ' sign=?, rounding=?, numeric_field=?, display_scale=?, '
                ' manual_allowed=?, lookup_sequence_id=?, description=?, updated_at=? '
                'WHERE id=?' % RATE_TYPE_TABLE,
                (name, 'price', 'fixed', 'rate_record', '+', 'round', 'unit_price',
                 '2', 1, sequence_id, desc, now, row[0]))
            print('  - [SKIP] rate_type %s 已存在（刷新）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, rate_class, calc_type, rate_source, sign, '
            ' rounding, numeric_field, display_scale, exclusion_group_id, '
            ' manual_allowed, mandatory, statistical, lookup_sequence_id, '
            ' description, created_at, updated_at, tenant_id) '
            "VALUES (?, ?, 'price', 'fixed', 'rate_record', '+', 'round', "
            " 'unit_price', '2', NULL, 1, 0, 0, ?, ?, ?, ?, ?)" % RATE_TYPE_TABLE,
            (code, name, sequence_id, desc, now, now, TENANT_DEFAULT))
        print('  + [NEW] rate_type %s' % code)


def _do_type(conn: sqlite3.Connection, now: str) -> None:
    if not _table_exists(conn, TYPES_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TYPES_TABLE)
        return
    # D-PO-16 已在 v177 播种 PO_SUBCONTRACT；任一委外行类型存在即跳过（不新增第二个行类型）
    row = conn.execute(
        'SELECT id, code FROM %s WHERE scope_bo=? AND level=? '
        ' AND (code=? OR line_category=?)' % TYPES_TABLE,
        (TYPE_SCOPE_BO, 'line', TYPE_CODE, TYPE_LINE_CATEGORY)).fetchone()
    if row:
        print('  - [SKIP] 行类型 %s/%s 已存在（id=%s, code=%s）'
              % (TYPE_SCOPE_BO, TYPE_LINE_CATEGORY, row[0], row[1]))
        return
    conn.execute(
        'INSERT INTO %s (code, name, scope_bo, level, line_category, '
        ' delivery_relevant, status, description, created_at) '
        "VALUES (?, ?, ?, 'line', ?, 1, 'active', ?, ?)" % TYPES_TABLE,
        (TYPE_CODE, TYPE_NAME, TYPE_SCOPE_BO, TYPE_LINE_CATEGORY, TYPE_DESC, now))
    print('  + [NEW] 行类型 %s/%s' % (TYPE_SCOPE_BO, TYPE_CODE))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v396] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v396] 开始: 工序委外种子')
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        conn.execute('BEGIN IMMEDIATE')
        _do_item_group(conn, now)
        _do_type(conn, now)
        _do_key_schema(conn, now)
        _do_lookup_sequence(conn, now)
        _do_rate_types(conn, now)
        conn.commit()
        print('[v396] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v396] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v396 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, ITEM_GROUP_TABLE) and not conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                % ITEM_GROUP_TABLE,
                (TENANT_DEFAULT, ITEM_GROUP_CODE)).fetchone():
            print('[v396 verify] FAIL: 缺物料分组 %s' % ITEM_GROUP_CODE)
            return False
        if _table_exists(conn, KEY_SCHEMA_TABLE):
            row = conn.execute(
                'SELECT key_fields FROM %s WHERE code=?' % KEY_SCHEMA_TABLE,
                (KEY_SCHEMA_CODE,)).fetchone()
            if not row:
                print('[v396 verify] FAIL: 缺 key_schema %s' % KEY_SCHEMA_CODE)
                return False
            fields = json.loads(row[0] or '[]')
            if sorted(fields) != sorted(KEY_SCHEMA_FIELDS):
                print('[v396 verify] FAIL: key_schema 字段不符: %s' % fields)
                return False
        if _table_exists(conn, SEQUENCE_TABLE) and not conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                % SEQUENCE_TABLE,
                (TENANT_DEFAULT, SEQUENCE_CODE)).fetchone():
            print('[v396 verify] FAIL: 缺 lookup_sequence %s' % SEQUENCE_CODE)
            return False
        if _table_exists(conn, RATE_TYPE_TABLE):
            for code, _name, _desc in RATE_TYPES:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                        % RATE_TYPE_TABLE,
                        (TENANT_DEFAULT, code)).fetchone():
                    print('[v396 verify] FAIL: 缺 rate_type %s' % code)
                    return False
        if _table_exists(conn, TYPES_TABLE) and not conn.execute(
                'SELECT 1 FROM %s WHERE scope_bo=? AND level=? AND line_category=?'
                % TYPES_TABLE,
                (TYPE_SCOPE_BO, 'line', TYPE_LINE_CATEGORY)).fetchone():
            print('[v396 verify] FAIL: 缺行类型 %s/%s'
                  % (TYPE_SCOPE_BO, TYPE_LINE_CATEGORY))
            return False
        print('[v396 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v396 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        # 被业务数据引用则不删（避免静默丢业务配置）
        if _table_exists(conn, 'rate_records') and _table_exists(conn, RATE_TYPE_TABLE):
            codes = [code for code, _n, _d in RATE_TYPES]
            marks = ','.join('?' * len(codes))
            used = conn.execute(
                'SELECT COUNT(1) FROM rate_records WHERE rate_type_id IN '
                '(SELECT id FROM %s WHERE code IN (%s))' % (RATE_TYPE_TABLE, marks),
                codes).fetchone()[0]
            if used:
                print('[v396 rollback] ABORT: 委外费率已被 %d 条价目行引用' % used)
                return False
        if _table_exists(conn, 'purchase_order_lines'):
            used = conn.execute(
                "SELECT COUNT(1) FROM purchase_order_lines WHERE work_order_operation_id "
                'IS NOT NULL').fetchone()[0]
            if used:
                print('[v396 rollback] ABORT: 已有 %d 条工序委外 PO 行' % used)
                return False
        if _table_exists(conn, 'items'):
            used = conn.execute(
                'SELECT COUNT(1) FROM items WHERE item_group_id IN '
                '(SELECT id FROM %s WHERE code=?)' % ITEM_GROUP_TABLE,
                (ITEM_GROUP_CODE,)).fetchone()[0]
            if used:
                print('[v396 rollback] ABORT: 物料分组已被 %d 个物料引用' % used)
                return False

        if _table_exists(conn, RATE_TYPE_TABLE):
            for code, _name, _desc in RATE_TYPES:
                conn.execute('DELETE FROM %s WHERE code=?' % RATE_TYPE_TABLE, (code,))
        if _table_exists(conn, SEQUENCE_TABLE):
            conn.execute('DELETE FROM %s WHERE code=?' % SEQUENCE_TABLE,
                         (SEQUENCE_CODE,))
        if _table_exists(conn, KEY_SCHEMA_TABLE):
            conn.execute('DELETE FROM %s WHERE code=?' % KEY_SCHEMA_TABLE,
                         (KEY_SCHEMA_CODE,))
        if _table_exists(conn, ITEM_GROUP_TABLE):
            conn.execute('DELETE FROM %s WHERE tenant_id=? AND code=?'
                         % ITEM_GROUP_TABLE, (TENANT_DEFAULT, ITEM_GROUP_CODE))
        conn.commit()
        print('[v396 rollback] 已删除委外种子（行类型 PO_SUBCONTRACT 保留，属 v177 基线）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v396 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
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
