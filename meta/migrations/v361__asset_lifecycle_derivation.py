# -*- coding: utf-8 -*-
"""[P0-8a A3/A4 2026-11-23] 资产生命周期单一事实收口（主库 rollout）

依据:
  docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §13.10.2（A3/A4 + D1）
  docs/specs/tasks-asset-p0-8a-lifecycle-service-2026-11-23.md T13
  （原计划编号 v360，已被 v360__action_confirmations 占用，顺延为 v361）

内容（只做资产域）:
  1. `equipment_installations` 部分唯一索引 `uk_install_active(equipment_id)
     WHERE dismantled_at IS NULL` —— DB 兜底「一个设备最多一条有效使用期」；
  2. 历史 `equipment.lifecycle_status` 按 `_derive_lifecycle` 口径回填
     （retired_at > active 投运 > active 安装 > 在库 > 草稿；D1：拆卸在用设备 → IN_STOCK）。

单一真源:
  索引 DDL 由 SchemaGenerator 从 equipment_installation.yaml 现场生成，不手抄。

不变量:
  - 迁移幂等：索引用 IF NOT EXISTS，回填按派升值比对后才 UPDATE；
  - verify 同时断言「索引存在」与「零行派生漂移」；
  - 回填是单向数据纠正，rollback 只删索引（完整还原用迁移前备份）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v361__asset_lifecycle_derivation'

INSTALLATION_TABLE = 'equipment_installations'
INSTALLATION_OBJECT_TABLE = 'equipment_installations'
EQUIPMENT_TABLE = 'equipment'
INDEX_NAME = 'uk_install_active'

#: 派生口径（与 AssetLifecycleService._derive_lifecycle 逐条对齐）
DERIVE_SQL = """
SELECT e.id AS id,
       CASE
         WHEN e.retired_at IS NOT NULL AND e.lifecycle_status = 'SCRAPPED' THEN 'SCRAPPED'
         WHEN e.retired_at IS NOT NULL THEN 'RETIRED'
         WHEN EXISTS (SELECT 1 FROM equipment_installations i
                      WHERE i.equipment_id = e.id AND i.dismantled_at IS NULL
                        AND i.commissioned_at IS NOT NULL) THEN 'IN_SERVICE'
         WHEN EXISTS (SELECT 1 FROM equipment_installations i
                      WHERE i.equipment_id = e.id AND i.dismantled_at IS NULL) THEN 'INSTALLED'
         WHEN EXISTS (SELECT 1 FROM equipment_installations i
                      WHERE i.equipment_id = e.id) THEN 'IN_STOCK'
         WHEN e.source_receipt_line_id IS NOT NULL
           OR e.source_inventory_txn_id IS NOT NULL THEN 'IN_STOCK'
         ELSE 'DRAFT'
       END AS derived
FROM equipment e
"""


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _installation_object():
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'table_name', None) == INSTALLATION_OBJECT_TABLE:
            return obj
    raise RuntimeError('声明缺对象: %s' % INSTALLATION_OBJECT_TABLE)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _index_sql():
    generator = _generator()
    obj = _installation_object()
    for sql in generator.generate_create_index(obj):
        if sql and INDEX_NAME in sql:
            return sql
    raise RuntimeError('声明缺索引生成: %s（equipment_installation.yaml indexes）' % INDEX_NAME)


def _active_duplicates(conn: sqlite3.Connection):
    return conn.execute(
        'SELECT equipment_id, COUNT(*) AS cnt FROM {0} WHERE dismantled_at IS NULL '
        'GROUP BY equipment_id HAVING COUNT(*) > 1'.format(INSTALLATION_TABLE)).fetchall()


def _drift_rows(conn: sqlite3.Connection):
    """回填后仍与派生口径不一致的行（应为空）。"""
    conn.execute('DROP TABLE IF EXISTS temp._asset_derived')
    conn.execute('CREATE TEMP TABLE _asset_derived AS ' + DERIVE_SQL)
    return conn.execute(
        'SELECT e.id, e.lifecycle_status, d.derived FROM equipment e '
        'JOIN _asset_derived d ON d.id = e.id '
        'WHERE e.lifecycle_status IS NOT d.derived').fetchall()


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v361] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v361] 开始: 资产生命周期单一事实收口')
        if not _table_exists(conn, EQUIPMENT_TABLE):
            raise RuntimeError('缺表 %s' % EQUIPMENT_TABLE)
        if not _table_exists(conn, INSTALLATION_TABLE):
            raise RuntimeError('缺表 %s' % INSTALLATION_TABLE)

        dup = _active_duplicates(conn)
        if dup:
            raise RuntimeError(
                '存在多 active 安装使用期，需先人工收口: %s' % dup[:10])

        conn.execute('BEGIN IMMEDIATE')
        conn.execute(_index_sql())
        print('  - [SYNC] 索引 %s' % INDEX_NAME)

        conn.execute('DROP TABLE IF EXISTS temp._asset_derived')
        conn.execute('CREATE TEMP TABLE _asset_derived AS ' + DERIVE_SQL)
        cur = conn.execute(
            'UPDATE equipment SET lifecycle_status = '
            '(SELECT d.derived FROM _asset_derived d WHERE d.id = equipment.id) '
            'WHERE lifecycle_status IS NOT '
            '(SELECT d.derived FROM _asset_derived d WHERE d.id = equipment.id)')
        print('  - [BACKFILL] lifecycle_status 回填 %s 行' % cur.rowcount)
        conn.commit()
        print('[v361] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v361] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v361 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (INDEX_NAME,)).fetchone()
        if not row:
            print('[v361 verify] FAIL: 缺索引 %s' % INDEX_NAME)
            ok = False
        else:
            sql = (row[0] or '').upper()
            if 'UNIQUE' not in sql or 'DISMANTLED_AT IS NULL' not in sql:
                print('[v361 verify] FAIL: 索引定义不符 %s' % INDEX_NAME)
                ok = False
        dup = _active_duplicates(conn)
        if dup:
            print('[v361 verify] FAIL: 仍有多 active 安装 %s' % dup[:10])
            ok = False
        drift = _drift_rows(conn)
        if drift:
            print('[v361 verify] FAIL: 派生漂移 %s 行 %s' % (len(drift), drift[:10]))
            ok = False
        print('[v361 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """只回退索引；lifecycle_status 回填是单向数据纠正，还原请用迁移前备份。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v361 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
        conn.commit()
        print('[v361 rollback] 完成（仅索引；状态回填需备份恢复）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v361 rollback] 失败: %s' % exc)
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
