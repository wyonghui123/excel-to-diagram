# -*- coding: utf-8 -*-
"""[v364 2026-11-24] MES 主数据 P1 枚举注册。

依据:
  docs/specs/spec-mes-masterdata-2026-11-24.md §25 实现裁定 + tasks T1

内容:
  · 追加既有枚举值：definition_kind += standard_operation；
    resource_group_kind += station / work_unit。
  · 新建枚举类型：supply_type / reason_code_scope / reason_category。

幂等:
  类型 / 值均先查后用，重复执行打印 [SKIP]；追加值不改变既有值顺序。

回滚:
  只删除本次新建类型及其值；既有类型的追加值保留（可能已被业务行引用）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v364__mes_masterdata_enums'

# 既有类型追加值：(enum_type_id, values)
ENUM_APPENDS = (
    ('definition_kind', (
        ('standard_operation', '标准工序', 'Standard Operation'),
    )),
    ('resource_group_kind', (
        ('station', '工位', 'Station'),
        ('work_unit', '工作单元', 'Work Unit'),
    )),
)

# 新建类型：(enum_type_id, 显示名, 描述, values)
ENUM_TYPES = (
    ('supply_type', '供应方式', '备件供应方式（推式领料 / 拉式倒冲）',
     (('push', '推式', 'Push'),
      ('pull', '拉式', 'Pull'))),
    ('reason_code_scope', '原因码适用范围', '原因码的业务域',
     (('production', '生产', 'Production'),
      ('quality', '质量', 'Quality'),
      ('wms', '仓储', 'WMS'),
      ('transport', '运输', 'Transport'),
      ('common', '通用', 'Common'))),
    ('reason_category', '原因码分类', '原因码的业务分类',
     (('scrap', '报废', 'Scrap'),
      ('reject', '拒收', 'Reject'),
      ('deviation', '偏差', 'Deviation'),
      ('downtime', '停机', 'Downtime'),
      ('exception', '异常', 'Exception'))),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _ensure_type(conn: sqlite3.Connection, type_id: str, type_name: str,
                 description: str) -> bool:
    row = conn.execute(
        'SELECT 1 FROM enum_types WHERE id=?', (type_id,)
    ).fetchone()
    if row:
        print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
        return True
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability, "
        "dimension_schema, description, created_at) "
        "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
        (type_id, type_name, description),
    )
    print('  - [NEW] 枚举类型 %s (%s)' % (type_id, type_name))
    return True


def _ensure_values(conn: sqlite3.Connection, type_id: str, values) -> int:
    created = 0
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values WHERE enum_type_id=?',
        (type_id,),
    ).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        exists = conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
            (type_id, code),
        ).fetchone()
        if exists:
            print('    - [SKIP] 枚举值 %s.%s 已存在' % (type_id, code))
            continue
        sort_order += 1
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (type_id, code, name, name_en, sort_order),
        )
        print('    - [NEW] 枚举值 %s.%s' % (type_id, code))
        created += 1
    return created


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v364] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v364] enum_types / enum_values 不存在，无法注册枚举')
            return False
        print('[v364] 注册 MES 主数据枚举')
        conn.execute('BEGIN IMMEDIATE')
        for type_id, values in ENUM_APPENDS:
            if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)
            ).fetchone():
                raise RuntimeError('既有枚举类型 %s 不存在' % type_id)
            print('  - 追加到既有类型 %s' % type_id)
            _ensure_values(conn, type_id, values)
        for type_id, type_name, description, values in ENUM_TYPES:
            _ensure_type(conn, type_id, type_name, description)
            _ensure_values(conn, type_id, values)
        conn.commit()
        print('[v364] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v364] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v364 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, values in ENUM_APPENDS:
            if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)
            ).fetchone():
                print('[v364 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            for code, _name, _en in values:
                if not conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code),
                ).fetchone():
                    print('[v364 verify] FAIL: 缺枚举值 %s.%s' % (type_id, code))
                    ok = False
        for type_id, _type_name, _description, values in ENUM_TYPES:
            if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)
            ).fetchone():
                print('[v364 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            actual = {
                r[0] for r in conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,)
                ).fetchall()
            }
            expected = {code for code, _n, _e in values}
            if not expected.issubset(actual):
                print('[v364 verify] FAIL: %s 缺值 %s' % (type_id, sorted(expected - actual)))
                ok = False
        print('[v364 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v364 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for type_id, _type_name, _description, _values in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
            print('  - [DROP] 枚举类型 %s' % type_id)
        for type_id, _values in ENUM_APPENDS:
            print('  - [KEEP] %s 的追加值保留（可能已被业务行引用）' % type_id)
        conn.commit()
        print('[v364 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v364 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v364 MES 主数据枚举注册')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
