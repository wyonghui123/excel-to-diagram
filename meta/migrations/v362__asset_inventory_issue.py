"""v362 · 资产 P0-8b 领料出库单落库与种子。

依据：docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §13.12；
      docs/specs/spec-asset-p0-8b-inventory-issue-2026-11-23.md §2.5。

内容：
  1. 建表 `inventory_issues` / `inventory_issue_lines` 及声明索引
     （DDL 全部由 SchemaGenerator 从 YAML 现场生成，不手抄）；
  2. `number_sequences`：`ISSUE_NO`（模式真源 = inventory_issue.yaml `seeds.numbering`）；
  3. `type_definitions`：头类型 `ISSUE_STD` 并绑定编号序列；
  4. `inventory_transaction_types`：`ISSUE_TO_WO` / `ISSUE_TO_COST_CENTER` / `ISSUE_TO_PROJECT`
     （`ISSUE_TO_ASSET` 已由 v357 种下）；
  5. 动作权限码（inventory_issue:*）。

不变量：
  - 幂等：按业务键先查后写，重复执行打印 [SKIP]；
  - 回滚：仅当两张表无数据时删表；种子被引用时 [KEEP]；
  - 不扩平台 CHECK、不改其他域表。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import yaml

MIGRATION_NAME = 'v362__asset_inventory_issue'

TENANT_ID = 1
HEADER_TABLE = 'inventory_issues'
LINE_TABLE = 'inventory_issue_lines'
TABLES = (HEADER_TABLE, LINE_TABLE)
SCOPE_BO = 'inventory_issue'

#: 移动类型: (code, name, category, direction, affects_on_hand, sort_order, description)
MOVEMENT_TYPES = (
    ('ISSUE_TO_WO', '工单领料出库', 'issue', 'out', 1, 68,
     '工单领料：扣减库存 + 工单成本归集'),
    ('ISSUE_TO_COST_CENTER', '费用领用出库', 'issue', 'out', 1, 69,
     '费用领用：扣减库存 + 费用中心归集'),
    ('ISSUE_TO_PROJECT', '项目领料出库', 'issue', 'out', 1, 71,
     '项目领料：扣减库存 + 项目成本归集'),
)


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _object_by_table(table: str):
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'table_name', None) == table:
            return obj
    raise RuntimeError('声明缺对象: %s' % table)


def _declaration() -> dict:
    """读取声明真源（编号序列 / 头类型 / 权限码）。"""
    root = Path(__file__).resolve().parents[2]
    path = root / 'meta' / 'schemas' / 'inventory_issue.yaml'
    with open(path, 'r', encoding='utf-8') as handle:
        return yaml.safe_load(handle) or {}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


# ────────────────────────────────────────────
# migrate 子步骤
# ────────────────────────────────────────────

def _do_tables(conn: sqlite3.Connection) -> None:
    generator = _generator()
    for table in TABLES:
        if _table_exists(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        obj = _object_by_table(table)
        create_sql = generator.generate_create_table(obj)
        if not create_sql:
            raise RuntimeError('生成 DDL 为空: %s' % table)
        conn.execute(create_sql)
        for index_sql in generator.generate_create_index(obj):
            if index_sql and index_sql.strip():
                conn.execute(index_sql)
        print('  - [NEW] 表 %s' % table)


def _do_numbering(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'number_sequences'):
        raise RuntimeError('number_sequences 不存在')
    numbering = (_declaration().get('seeds') or {}).get('numbering')
    if not isinstance(numbering, dict) or not numbering.get('code'):
        raise RuntimeError('inventory_issue.yaml 缺 seeds.numbering 声明')
    code = numbering['code']
    if conn.execute('SELECT id FROM number_sequences WHERE code=?',
                    (code,)).fetchone():
        print('  - [SKIP] 编号序列 %s 已存在' % code)
        return
    conn.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        'start_value, on_exhaust, status, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (code, numbering.get('name'), numbering.get('pattern'),
         numbering.get('date_field'), int(numbering.get('start_value') or 1),
         numbering.get('on_exhaust') or 'error',
         '领料出库单编号（声明真源 meta/schemas/inventory_issue.yaml seeds.numbering）',
         _now()))
    print('  - [NEW] 编号序列 %s（%s）' % (code, numbering.get('pattern')))


def _do_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'type_definitions'):
        raise RuntimeError('type_definitions 不存在')
    types = (_declaration().get('seeds') or {}).get('types') or []
    seq_row = conn.execute(
        'SELECT id FROM number_sequences WHERE code=?',
        ((_declaration().get('seeds') or {}).get('numbering', {}).get('code'),)
    ).fetchone()
    seq_id = seq_row[0] if seq_row else None
    for item in types:
        if item.get('level') != 'header':
            continue
        code = item.get('code')
        row = conn.execute(
            'SELECT id, number_sequence_id FROM type_definitions '
            'WHERE scope_bo=? AND level=? AND code=?',
            (SCOPE_BO, 'header', code)).fetchone()
        if row:
            if seq_id and not row[1]:
                conn.execute(
                    'UPDATE type_definitions SET number_sequence_id=? WHERE id=?',
                    (seq_id, row[0]))
                print('  - [BIND] 头类型 %s → 编号序列 id=%s' % (code, seq_id))
            else:
                print('  - [SKIP] 头类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, document_category, status, '
            ' description, created_at) '
            "VALUES (?, ?, ?, 'header', ?, 'active', ?, ?)",
            (code, item.get('name'), SCOPE_BO,
             item.get('document_category') or 'standard',
             '领料出库单标准类型（声明真源 inventory_issue.yaml seeds.types）',
             _now()))
        new_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        if seq_id:
            conn.execute(
                'UPDATE type_definitions SET number_sequence_id=? WHERE id=?',
                (seq_id, new_id))
        print('  - [NEW] 头类型 %s（绑定序列 id=%s）' % (code, seq_id))


def _do_movement_types(conn: sqlite3.Connection) -> None:
    table = 'inventory_transaction_types'
    if not _table_exists(conn, table):
        raise RuntimeError('%s 不存在' % table)
    for code, name, category, direction, affects, sort_order, desc in MOVEMENT_TYPES:
        if conn.execute('SELECT id FROM %s WHERE code=?' % table,
                        (code,)).fetchone():
            print('  - [SKIP] 移动类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, category, direction, affects_on_hand, '
            'status, sort_order, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)" % table,
            (code, name, category, direction, affects, sort_order, desc, _now()))
        print('  - [NEW] 移动类型 %s（%s）' % (code, name))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在，跳过权限种子')
        return
    perms = (_declaration().get('seeds') or {}).get('permissions') or []
    cols = _existing_columns(conn, 'permissions')
    for code in perms:
        row = conn.execute(
            'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
        if row:
            print('  - [SKIP] 权限 %s 已存在' % code)
            continue
        # 不同时期 permissions 表列不一致：只写实际存在的列
        payload = {'code': code, 'name': code}
        if 'description' in cols:
            payload['description'] = '领料出库单动作权限'
        if 'resource_type' in cols:
            payload['resource_type'] = SCOPE_BO
        if 'action' in cols:
            payload['action'] = code.split(':')[-1]
        if 'status' in cols:
            payload['status'] = 'active'
        if 'created_at' in cols:
            payload['created_at'] = _now()
        names = ', '.join(payload.keys())
        marks = ', '.join(['?'] * len(payload))
        conn.execute('INSERT INTO permissions (%s) VALUES (%s)' % (names, marks),
                     tuple(payload.values()))
        print('  - [NEW] 权限 %s' % code)


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v362] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v362] 开始: 领料出库单落库与种子')
        conn.execute('BEGIN IMMEDIATE')
        _do_tables(conn)
        _do_numbering(conn)
        _do_types(conn)
        _do_movement_types(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v362] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v362] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True

    # 1) 两张表与关键列
    required = {
        HEADER_TABLE: ('issue_no', 'issue_type', 'status', 'org_id',
                       'reversal_of_issue_id', 'version'),
        LINE_TABLE: ('inventory_issue_id', 'line_no', 'item_id', 'qty',
                     'charge_basis', 'issued_qty'),
    }
    for table, columns in required.items():
        if not _table_exists(conn, table):
            print('[v362 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        actual = _existing_columns(conn, table)
        for column in columns:
            if column not in actual:
                print('[v362 verify] FAIL: %s 缺列 %s' % (table, column))
                ok = False

    # 2) 唯一索引
    for name in ('uk_inventory_issue_no', 'uk_inventory_issue_source',
                 'uk_inventory_issue_line'):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (name,)).fetchone()
        if not row:
            print('[v362 verify] FAIL: 缺索引 %s' % name)
            ok = False
        elif 'UNIQUE' not in (row[0] or '').upper():
            print('[v362 verify] FAIL: 索引非唯一 %s' % name)
            ok = False

    # 3) 编号序列 + 头类型绑定
    seeds = _declaration().get('seeds') or {}
    numbering = seeds.get('numbering') or {}
    seq = conn.execute(
        'SELECT id, pattern, status FROM number_sequences WHERE code=?',
        (numbering.get('code'),)).fetchone()
    if not seq:
        print('[v362 verify] FAIL: 缺编号序列 %s' % numbering.get('code'))
        ok = False
    elif seq[1] != numbering.get('pattern') or seq[2] != 'active':
        print('[v362 verify] FAIL: 编号序列模式不符 %s' % numbering.get('code'))
        ok = False
    type_row = conn.execute(
        'SELECT id, number_sequence_id, status FROM type_definitions '
        'WHERE scope_bo=? AND level=? AND code=?',
        (SCOPE_BO, 'header', 'ISSUE_STD')).fetchone()
    if not type_row:
        print('[v362 verify] FAIL: 缺头类型 ISSUE_STD')
        ok = False
    elif not type_row[1]:
        print('[v362 verify] FAIL: 头类型 ISSUE_STD 未绑定编号序列')
        ok = False
    elif type_row[2] != 'active':
        print('[v362 verify] FAIL: 头类型 ISSUE_STD 非 active')
        ok = False

    # 4) 移动类型
    table = 'inventory_transaction_types'
    for code, _name, category, direction, affects, _sort, _desc in MOVEMENT_TYPES:
        row = conn.execute(
            'SELECT category, direction, affects_on_hand, status FROM %s '
            'WHERE code=?' % table, (code,)).fetchone()
        if not row:
            print('[v362 verify] FAIL: 缺移动类型 %s' % code)
            ok = False
        elif (row[0], row[1], int(row[2]), row[3]) != (
                category, direction, int(affects), 'active'):
            print('[v362 verify] FAIL: 移动类型属性不符 %s' % code)
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v362 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v362 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回滚：无数据时删表；种子被引用则保留。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v362 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in (LINE_TABLE, HEADER_TABLE):
            if not _table_exists(conn, table):
                continue
            used = conn.execute('SELECT 1 FROM %s LIMIT 1' % table).fetchone()
            if used:
                print('  - [KEEP] 表 %s 已有数据，跳过删除' % table)
                continue
            conn.execute('DROP TABLE %s' % table)
            print('  - [DROP] 表 %s' % table)

        # 头类型仅在无单据引用时移除
        row = conn.execute(
            'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
            (SCOPE_BO, 'header', 'ISSUE_STD')).fetchone()
        if row:
            ref = None
            if _table_exists(conn, HEADER_TABLE):
                ref = conn.execute(
                    'SELECT 1 FROM %s WHERE document_type_id=? LIMIT 1' % HEADER_TABLE,
                    (row[0],)).fetchone()
            if ref:
                print('  - [KEEP] 头类型 ISSUE_STD 已被单据引用')
            else:
                conn.execute('DELETE FROM type_definitions WHERE id=?', (row[0],))
                print('  - [DROP] 头类型 ISSUE_STD')

        numbering = (_declaration().get('seeds') or {}).get('numbering') or {}
        row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                           (numbering.get('code'),)).fetchone()
        if row:
            bound = conn.execute(
                'SELECT 1 FROM type_definitions WHERE number_sequence_id=? LIMIT 1',
                (row[0],)).fetchone()
            if bound:
                print('  - [KEEP] 编号序列 %s 仍被类型引用' % numbering.get('code'))
            else:
                conn.execute('DELETE FROM number_sequences WHERE id=?', (row[0],))
                print('  - [DROP] 编号序列 %s' % numbering.get('code'))

        for code, _n, _c, _d, _a, _s, _desc in MOVEMENT_TYPES:
            used = conn.execute(
                'SELECT 1 FROM inventory_transactions WHERE transaction_type_id IN '
                '(SELECT id FROM inventory_transaction_types WHERE code=?) LIMIT 1',
                (code,)).fetchone() if _table_exists(conn, 'inventory_transactions') else None
            if used:
                print('  - [KEEP] 移动类型 %s 已有事务引用' % code)
                continue
            conn.execute('DELETE FROM inventory_transaction_types WHERE code=?', (code,))
            print('  - [DROP] 移动类型 %s' % code)

        perms = (_declaration().get('seeds') or {}).get('permissions') or []
        for code in perms:
            conn.execute('DELETE FROM permissions WHERE code=?', (code,))
        conn.commit()
        print('[v362 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v362 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v362 领料出库单迁移')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
