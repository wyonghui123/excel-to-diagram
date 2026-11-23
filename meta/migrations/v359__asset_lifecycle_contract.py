# -*- coding: utf-8 -*-
"""[P0-8a T2 2026-11-23] 资产生命周期服务落库契约（主库 rollout）

依据:
  docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §13.9（v2 契约）
  docs/specs/tasks-asset-p0-8a-lifecycle-service-2026-11-23.md T1 / T2

内容（只做资产域，不碰其它会话对象）:
  1. `equipment` 补列 `source_inventory_txn_id` —— 领用建卡的来源事实，
     幂等键 `(source_inventory_txn_id, card_seq)` 的载体；
  2. 建两条幂等唯一索引：`uk_equipment_receipt_card` / `uk_equipment_issue_card`；
  3. `control_parameter_defs` + `control_parameter_values` 补
     `asset.registration.default_asset_class`（建卡默认资产类别）。

单一真源:
  DDL（列 / 索引）一律由 SchemaGenerator 从 meta/schemas/equipment.yaml 现场生成，
  本文件不手抄列定义与索引列。

不变量:
  - 唯一索引允许 NULL 重复（SQLite 语义），手工设备不受影响；
  - 全部幂等：列按 PRAGMA 先查、索引用 IF NOT EXISTS、参数按业务键先查后写。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v359__asset_lifecycle_contract'

TENANT_ID = 1
EQUIPMENT_TABLE = 'equipment'
EQUIPMENT_OBJECT_TABLE = 'equipment'

#: equipment 需要补的列（db_column）
ADD_COLUMNS = ('source_inventory_txn_id',)

#: 需要补齐的幂等唯一索引（名字来自 yaml indexes 声明）
NEW_INDEXES = ('uk_equipment_receipt_card', 'uk_equipment_issue_card')

#: 新参数: (code, name, domain, value_type, default_value, description)
PARAM_DEFAULT_ASSET_CLASS = (
    'asset.registration.default_asset_class', '台账默认资产类别', 'procurement',
    'string', 'PRODUCTION',
    '收货 / 领用建卡未指定类别时使用；取值须在 equipment.asset_class 声明枚举内',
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


def _equipment_object():
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'table_name', None) == EQUIPMENT_OBJECT_TABLE:
            return obj
    raise RuntimeError('声明缺对象: %s' % EQUIPMENT_OBJECT_TABLE)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _column_defs(generator, obj) -> dict:
    """从生成的 CREATE TABLE 里提取「列名 -> 列定义」。"""
    sql = generator.generate_create_table(obj)
    if not sql:
        return {}
    body = sql[sql.index('(') + 1: sql.rindex(')')]
    defs = {}
    for raw in body.split(',\n'):
        part = raw.strip().rstrip(',').strip()
        if not part:
            continue
        name = part.split()[0].strip('"`[]')
        if name.upper() in ('UNIQUE', 'FOREIGN', 'PRIMARY', 'CHECK', 'CONSTRAINT'):
            continue
        defs[name] = part
    return defs


def _new_index_sqls(generator, obj):
    """只挑出本迁移负责的两条索引 DDL（名字以声明为准）。"""
    picked = []
    for sql in generator.generate_create_index(obj):
        if not sql or not sql.strip():
            continue
        if any(name in sql for name in NEW_INDEXES):
            picked.append(sql)
    return picked


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def _do_column(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, EQUIPMENT_TABLE):
        raise RuntimeError('缺表 %s（无法补列）' % EQUIPMENT_TABLE)
    generator = _generator()
    obj = _equipment_object()
    existing = _existing_columns(conn, EQUIPMENT_TABLE)
    defs = _column_defs(generator, obj)
    for column in ADD_COLUMNS:
        if column in existing:
            print('  - [SKIP] 列 %s.%s 已存在' % (EQUIPMENT_TABLE, column))
            continue
        column_def = defs.get(column)
        if not column_def:
            raise RuntimeError('声明缺列定义: %s.%s' % (EQUIPMENT_TABLE, column))
        conn.execute('ALTER TABLE %s ADD COLUMN %s' % (EQUIPMENT_TABLE, column_def))
        print('  - [NEW] 列 %s.%s' % (EQUIPMENT_TABLE, column))


def _do_indexes(conn: sqlite3.Connection) -> None:
    generator = _generator()
    obj = _equipment_object()
    sqls = _new_index_sqls(generator, obj)
    found = {name for name in NEW_INDEXES for sql in sqls if name in sql}
    missing = set(NEW_INDEXES) - found
    if missing:
        raise RuntimeError('声明缺索引生成: %s' % sorted(missing))
    for sql in sqls:
        conn.execute(sql)
    print('  - [SYNC] 索引 %s' % ', '.join(NEW_INDEXES))


def _do_parameter(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        raise RuntimeError('control_parameter_defs 不存在')
    if not _table_exists(conn, 'control_parameter_values'):
        raise RuntimeError('control_parameter_values 不存在')
    code, name, domain, value_type, default_value, desc = PARAM_DEFAULT_ASSET_CLASS
    now = _now()
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
        (TENANT_ID, code)).fetchone()
    if row:
        conn.execute(
            'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
            'default_value=?, description=?, updated_at=? WHERE id=?',
            (name, domain, value_type, default_value, desc, now, row[0]))
        def_id = row[0]
        print('  - [SYNC] 参数 %s' % code)
    else:
        cur = conn.execute(
            'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
            'default_value, description, status, created_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (code, name, domain, value_type, default_value, desc, now, TENANT_ID))
        def_id = cur.lastrowid
        print('  - [NEW] 参数 %s' % code)

    value_row = conn.execute(
        'SELECT id FROM control_parameter_values WHERE control_parameter_id=? '
        'AND tenant_id=? AND org_id IS NULL AND document_type_id IS NULL '
        'AND line_type_id IS NULL AND item_group_id IS NULL',
        (def_id, TENANT_ID)).fetchone()
    if value_row:
        conn.execute(
            "UPDATE control_parameter_values SET value=?, status='active' WHERE id=?",
            (default_value, value_row[0]))
        print('  - [SYNC] 参数值 %s' % code)
        return
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, '
        'specificity_rank, value, status, created_at, tenant_id) '
        "VALUES (?, 100, ?, 'active', ?, ?)",
        (def_id, default_value, now, TENANT_ID))
    print('  - [NEW] 参数值 %s' % code)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v359] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v359] 开始: 资产生命周期服务落库契约')
        conn.execute('BEGIN IMMEDIATE')
        _do_column(conn)
        _do_indexes(conn)
        _do_parameter(conn)
        conn.commit()
        print('[v359] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v359] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True

    # 1) 列已存在，且与声明定义一致（可空）
    if not _table_exists(conn, EQUIPMENT_TABLE):
        print('[v359 verify] FAIL: 缺表 %s' % EQUIPMENT_TABLE)
        return False
    actual = _existing_columns(conn, EQUIPMENT_TABLE)
    for column in ADD_COLUMNS:
        if column not in actual:
            print('[v359 verify] FAIL: %s 缺列 %s' % (EQUIPMENT_TABLE, column))
            ok = False

    # 2) 幂等唯一索引存在且为 UNIQUE，列集合符合声明
    generator = _generator()
    obj = _equipment_object()
    expected = {}
    for sql in _new_index_sqls(generator, obj):
        for name in NEW_INDEXES:
            if name in sql:
                expected[name] = sql
    for name in NEW_INDEXES:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (name,)).fetchone()
        if not row:
            print('[v359 verify] FAIL: 缺索引 %s' % name)
            ok = False
            continue
        index_sql = row[0] or ''
        if 'UNIQUE' not in index_sql.upper():
            print('[v359 verify] FAIL: 索引非唯一 %s' % name)
            ok = False
        for column in ('source_receipt_line_id', 'source_inventory_txn_id', 'card_seq'):
            if column in expected.get(name, '') and column not in index_sql:
                print('[v359 verify] FAIL: 索引 %s 缺列 %s' % (name, column))
                ok = False

    # 3) 参数定义 + 全局取值
    code, _n, domain, value_type, default_value, _d = PARAM_DEFAULT_ASSET_CLASS
    row = conn.execute(
        'SELECT id, domain, value_type, default_value, status '
        'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
        (TENANT_ID, code)).fetchone()
    if not row:
        print('[v359 verify] FAIL: 缺参数 %s' % code)
        ok = False
    else:
        if row[1] != domain or row[2] != value_type or row[4] != 'active':
            print('[v359 verify] FAIL: 参数属性不符 %s' % code)
            ok = False
        if str(row[3]) != str(default_value):
            print('[v359 verify] FAIL: 参数默认值不符 %s (%r != %r)'
                  % (code, row[3], default_value))
            ok = False
        value_row = conn.execute(
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
        if not value_row:
            print('[v359 verify] FAIL: 缺全局参数值 %s' % code)
            ok = False
        elif str(value_row[0]) != str(default_value) or value_row[1] != 'active':
            print('[v359 verify] FAIL: 全局参数值不符 %s' % code)
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v359 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v359 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回退索引与参数；列删除受 SQLite 版本限制，失败时保留并提示用备份恢复。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v359 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for name in NEW_INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
            print('  - [DROP] 索引 %s' % name)

        code = PARAM_DEFAULT_ASSET_CLASS[0]
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'DELETE FROM control_parameter_values WHERE control_parameter_id=?',
                (row[0],))
            conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (row[0],))
            print('  - [DROP] 参数 %s' % code)

        for column in ADD_COLUMNS:
            try:
                conn.execute('ALTER TABLE %s DROP COLUMN %s'
                             % (EQUIPMENT_TABLE, column))
                print('  - [DROP] 列 %s.%s' % (EQUIPMENT_TABLE, column))
            except sqlite3.Error:
                print('  - [KEEP] 列 %s.%s（当前 SQLite 不支持 DROP COLUMN，'
                      '需用迁移前备份恢复）' % (EQUIPMENT_TABLE, column))
        conn.commit()
        print('[v359 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v359 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _bootstrap()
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
