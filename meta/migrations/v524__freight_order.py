# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移兼容 SQLite/PG 连接，sqlite_master 与 datetime('now') 由兼容层翻译
"""v524 —— 最小运费结算单 freight_orders / freight_order_lines（P2-b）。

依据 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
  §4.5.5（计费事实独立于货物发票）与 §6:288-292（P2-b 最小 freight_order）。

内容:
  ① 建表 freight_orders / freight_order_lines（DDL 来自声明，不手抄）；
  ② 建声明的唯一/普通索引；
  ③ 种子编号序列 FRT：FRT-{DATE:yyyymmdd}-{SEQ:6}，按计费日期复位；
  ④ 不建菜单、不种权限、不改既有单据。

幂等: 建表/索引 IF NOT EXISTS；序列存在即跳过。
回滚: 只新增对象，旧代码不读；删表即可回滚（本迁移不自动删）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v524__freight_order'

OBJECT_IDS = ('freight_order', 'freight_order_line')

NUMBER_SEQUENCE = (
    'FRT', '运费结算单编号', 'FRT-{DATE:yyyymmdd}-{SEQ:6}', 'freight_date', 1,
    'error', '运费结算单取号：FRT-日期-6 位流水，按计费日期复位',
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _objects() -> tuple:
    """取声明对象与 DDL（表 + 索引），不手抄 SQL。"""
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects
    wanted = set(OBJECT_IDS)
    found = {}
    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) in wanted:
            found[obj.id] = obj
    missing = wanted - set(found)
    if missing:
        raise RuntimeError('声明缺对象: %s' % ', '.join(sorted(missing)))
    generator = SchemaGenerator('sqlite')
    ddl = []
    for object_id in OBJECT_IDS:
        obj = found[object_id]
        ddl.append(generator.generate_create_table(obj))
        ddl.extend(generator.generate_create_index(obj))
    return tuple(found.values()), ddl


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _sequence_id(conn: sqlite3.Connection):
    row = conn.execute('SELECT id FROM number_sequences WHERE code = ?',
                       (NUMBER_SEQUENCE[0],)).fetchone()
    return int(row[0]) if row else None


def migrate_conn(conn) -> bool:
    """在当前连接（SQLite 或 PG 兼容连接）上执行迁移，内部 commit/rollback。"""
    try:
        objects, ddl = _objects()
    except Exception as exc:  # noqa: BLE001
        print('[v524] 生成 DDL 失败: %s' % exc)
        return False

    try:
        print('[v524] 开始: 最小运费结算单')
        for statement in ddl:
            if statement:
                conn.execute(statement)
        # 索引依赖 tenant_id 等注入列，重建一次声明索引确保齐全
        print('[v524] [DDL] %s 就绪'
              % ' / '.join(getattr(obj, 'table_name', obj.id) or obj.id
                           for obj in objects))

        if _sequence_id(conn) is not None:
            print('[v524] [SKIP] 编号序列 FRT 已存在')
        else:
            conn.execute(
                'INSERT INTO number_sequences '
                '(code, name, pattern, scope_fields, date_field, start_value, '
                ' on_exhaust, preview, status, description, created_at) '
                "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
                (NUMBER_SEQUENCE[0], NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2],
                 NUMBER_SEQUENCE[3], NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5],
                 NUMBER_SEQUENCE[6]))
            print('[v524] [NEW] 编号序列 FRT')

        conn.commit()
        print('[v524] 完成')
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v524] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    problems = []
    for table in ('freight_orders', 'freight_order_lines'):
        if not _has_table(conn, table):
            problems.append('%s 缺失' % table)
    if _sequence_id(conn) is None:
        problems.append('编号序列 FRT 缺失')
    if problems:
        print('[v524 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v524 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v524 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()