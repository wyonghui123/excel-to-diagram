"""[v480 2026-12-08] HCM M1 主数据 schema 定向补齐

依据:
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §3 / §7
  meta/schemas/{org_hierarchy,job_family,job_grade,probation,object_change_log}.yaml
  meta/tools/sync_schema.py --check --against snapshot 漂移报告

范围:
  1. 建缺失表: org_hierarchy / job_family / job_grade / probation / object_change_log（含索引）；
     同时对 M1 既有四表（org_unit / position / employment / assignment）做存在性兜底
     （已存在则 [SKIP]，不回收、不改列，避免影响既有数据）。
  2. 注册枚举: hcm_job_master_status / hcm_change_entity / hcm_change_type（schema_lint LINT-2）。

单一真源:
  DDL 一律由 SchemaGenerator 从 meta/schemas/*.yaml 现场生成，不在本文件手抄列定义。

幂等: 表/枚举逐项先查后建；重复执行打印 [SKIP]。
回滚: 只回收本迁移新建的 5 张表；有数据时拒绝删除（避免误删）。M1 既有四表不回滚。
     枚举只删除本迁移注册的 3 个类型。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v480__hcm_m1_master_data_rollout'

#: 本迁移负责新建的表（回滚只回收这些）
NEW_TABLES = (
    'org_hierarchy',
    'job_family',
    'job_grade',
    'probation',
    'object_change_log',
)

#: 存在性兜底：M1 既有四表（已在 generated_schema 中声明，此处只补建不回收）
EXISTING_HCM_TABLES = (
    'org_unit',
    'position',
    'employment',
    'assignment',
)

ALL_TABLES = EXISTING_HCM_TABLES + NEW_TABLES

#: 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('hcm_job_master_status', '职务族职级状态', (
        ('active', '启用', 'active'),
        ('inactive', '停用', 'inactive'),
    )),
    ('hcm_change_entity', '变更对象类型', (
        ('employment', '雇佣关系', 'employment'),
        ('assignment', '任职', 'assignment'),
        ('position', '岗位', 'position'),
        ('org_unit', '人事组织', 'org_unit'),
        ('probation', '试用期', 'probation'),
    )),
    ('hcm_change_type', '变更类型', (
        ('create', '创建', 'create'),
        ('update', '修改', 'update'),
        ('end', '结束', 'end'),
        ('correct', '更正', 'correct'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


# ────────────────────────────────────────────
# 基础设施
# ────────────────────────────────────────────

def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _objects_by_table():
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    mapping = {}
    for obj in get_all_meta_objects():
        table = getattr(obj, 'table_name', None)
        if table:
            mapping[table] = obj
    return mapping


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _column_defs(generator, obj) -> dict:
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


# ────────────────────────────────────────────
# migrate
# ────────────────────────────────────────────

def _do_enums(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        else:
            print('  - [SKIP] enum_type %s' % enum_type_id)
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_create_tables(conn: sqlite3.Connection) -> None:
    generator = _generator()
    by_table = _objects_by_table()
    for table in ALL_TABLES:
        if _table_exists(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        obj = by_table.get(table)
        if obj is None:
            raise RuntimeError('声明缺对象: %s' % table)
        create_sql = generator.generate_create_table(obj)
        if not create_sql:
            raise RuntimeError('生成 DDL 为空: %s' % table)
        conn.execute(create_sql)
        for index_sql in generator.generate_create_index(obj):
            if index_sql and index_sql.strip():
                conn.execute(index_sql)
        print('  - [NEW] 表 %s' % table)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v480] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v480] 开始: HCM M1 主数据 schema 补齐')
        conn.execute('BEGIN IMMEDIATE')
        _do_create_tables(conn)
        _do_enums(conn)
        conn.commit()
        print('[v480] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v480] 失败: %s' % exc)
        raise
    finally:
        conn.close()


# ────────────────────────────────────────────
# verify / rollback
# ────────────────────────────────────────────

def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v480 verify] FAIL: DB 不存在')
        return False
    generator = _generator()
    by_table = _objects_by_table()
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                print('[v480 verify] FAIL: 缺表 %s' % table)
                ok = False
                continue
            expected = set(_column_defs(generator, by_table[table]))
            missing = expected - _existing_columns(conn, table)
            if missing:
                print('[v480 verify] FAIL: %s 缺列 %s' % (table, sorted(missing)))
                ok = False
        if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                if not conn.execute(
                        'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                    print('[v480 verify] FAIL: 缺枚举类型 %s' % enum_type_id)
                    ok = False
                    continue
                count = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (enum_type_id,)).fetchone()[0]
                if count < len(values):
                    print('[v480 verify] FAIL: 枚举 %s 值不足 %s/%s'
                          % (enum_type_id, count, len(values)))
                    ok = False
        if ok:
            print('[v480 verify] PASS')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v480 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                continue
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if count:
                print('[v480 rollback] 拒绝: 表 %s 含 %s 行数据' % (table, count))
                return False
        conn.execute('BEGIN IMMEDIATE')
        for table in NEW_TABLES:
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - DROP 表 %s' % table)
        if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
            placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_values WHERE enum_type_id IN (%s)'
                         % placeholders, ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_types WHERE id IN (%s)' % placeholders,
                         ENUM_TYPE_IDS)
            print('  - DELETE %s 个枚举类型' % len(ENUM_TYPE_IDS))
        conn.commit()
        print('[v480 rollback] 回滚提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v480 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback