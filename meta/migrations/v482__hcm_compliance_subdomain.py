"""v482 — HCM 合规子域（背景调查 / 职业健康 / 安全许可）

依据:
  docs/specs/spec-hcm-compliance-subdomain-2026-12-09.md §3 / §7 / §9（M3-3a）
  meta/schemas/{compliance_def,compliance_requirement,background_check,
                occupational_health_exam,occupational_health_exam_factor,
                safety_permit}.yaml
  meta/tools/sync_schema.py --check --against snapshot 漂移报告

范围（M3-3a 元数据与准入）:
  1. 建 6 张表（含索引）:
     compliance_defs / compliance_requirements / background_checks /
     occupational_health_exams / occupational_health_exam_factors / safety_permits
  2. 注册 9 个枚举（schema_lint LINT-2 口径）。

不在本迁移:
  - compliance.* 事件接入（M3-3b）
  - 到期扫描 / 看板（M3-3b）

单一真源:
  DDL 一律由 SchemaGenerator 从 meta/schemas/*.yaml 现场生成，不在本文件手抄列定义。

幂等: 表 / 枚举逐项先查后建；重复执行打印 [SKIP]。
回滚: 只回收本迁移新建的 6 张表（有数据时拒绝删除）；枚举只删除本迁移注册的 9 个类型。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v482__hcm_compliance_subdomain'

#: 本迁移负责新建的表（回滚只回收这些）
NEW_TABLES = (
    'compliance_defs',
    'compliance_requirements',
    'background_checks',
    'occupational_health_exams',
    'occupational_health_exam_factors',
    'safety_permits',
)

ALL_TABLES = NEW_TABLES

#: 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('compliance_def_type', '合规类型', (
        ('background', '背景调查', 'background'),
        ('health_factor', '职业健康危害因素', 'health_factor'),
        ('permit', '安全作业许可', 'permit'),
    )),
    ('compliance_def_status', '合规定义状态', (
        ('active', '启用', 'active'),
        ('inactive', '已停用', 'inactive'),
    )),
    ('compliance_requirement_scope_type', '合规要求作用域类型', (
        ('position', '岗位', 'position'),
        ('assignment', '任职', 'assignment'),
        ('org_unit', '组织', 'org_unit'),
        ('site', '场站', 'site'),
        ('project', '项目', 'project'),
    )),
    ('background_check_status', '背景调查流程状态', (
        ('requested', '已发起', 'requested'),
        ('in_progress', '进行中', 'in_progress'),
        ('completed', '已完成', 'completed'),
        ('cancelled', '已取消', 'cancelled'),
    )),
    ('background_check_result', '背景调查结论', (
        ('pass', '通过', 'pass'),
        ('conditional', '有条件通过', 'conditional'),
        ('fail', '不通过', 'fail'),
    )),
    ('health_exam_type', '职业健康检查类型', (
        ('pre_employment', '上岗前', 'pre_employment'),
        ('periodic', '在岗期间', 'periodic'),
        ('post_transfer', '转岗', 'post_transfer'),
        ('exit', '离岗', 'exit'),
    )),
    ('health_exam_fitness', '职业健康准入结论', (
        ('fit', '合格', 'fit'),
        ('fit_with_restriction', '带限制合格', 'fit_with_restriction'),
        ('unfit', '不合格', 'unfit'),
    )),
    ('safety_permit_scope_type', '安全许可范围类型', (
        ('site', '场站', 'site'),
        ('org_unit', '组织', 'org_unit'),
        ('position', '岗位', 'position'),
    )),
    ('compliance_reason_code', '合规阻断原因码', (
        ('BACKGROUND_CHECK_MISSING', '背景调查缺失或未完成', 'BACKGROUND_CHECK_MISSING'),
        ('BACKGROUND_CHECK_FAILED', '背景调查不通过', 'BACKGROUND_CHECK_FAILED'),
        ('BACKGROUND_CHECK_EXPIRED', '背景调查已过期', 'BACKGROUND_CHECK_EXPIRED'),
        ('BACKGROUND_CHECK_CONDITIONAL', '背景调查有条件通过', 'BACKGROUND_CHECK_CONDITIONAL'),
        ('HEALTH_EXAM_MISSING', '职业健康检查缺失', 'HEALTH_EXAM_MISSING'),
        ('HEALTH_UNFIT', '职业健康检查不合格', 'HEALTH_UNFIT'),
        ('HEALTH_RESTRICTED', '职业健康检查带限制', 'HEALTH_RESTRICTED'),
        ('HEALTH_EXPIRED', '职业健康检查已过期', 'HEALTH_EXPIRED'),
        ('SAFETY_PERMIT_MISSING', '安全作业许可缺失', 'SAFETY_PERMIT_MISSING'),
        ('SAFETY_PERMIT_EXPIRED', '安全作业许可已过期', 'SAFETY_PERMIT_EXPIRED'),
        ('SAFETY_PERMIT_REVOKED', '安全作业许可已撤销', 'SAFETY_PERMIT_REVOKED'),
        ('SAFETY_PERMIT_SUSPENDED', '安全作业许可已暂停', 'SAFETY_PERMIT_SUSPENDED'),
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
        print('[v482] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v482] 开始: HCM 合规子域建表 + 枚举')
        conn.execute('BEGIN IMMEDIATE')
        _do_create_tables(conn)
        _do_enums(conn)
        conn.commit()
        print('[v482] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v482] 失败: %s' % exc)
        raise
    finally:
        conn.close()


# ────────────────────────────────────────────
# verify / rollback
# ────────────────────────────────────────────

def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v482 verify] FAIL: DB 不存在')
        return False
    generator = _generator()
    by_table = _objects_by_table()
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                print('[v482 verify] FAIL: 缺表 %s' % table)
                ok = False
                continue
            expected = set(_column_defs(generator, by_table[table]))
            missing = expected - _existing_columns(conn, table)
            if missing:
                print('[v482 verify] FAIL: %s 缺列 %s' % (table, sorted(missing)))
                ok = False
        if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                if not conn.execute(
                        'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                    print('[v482 verify] FAIL: 缺枚举类型 %s' % enum_type_id)
                    ok = False
                    continue
                count = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (enum_type_id,)).fetchone()[0]
                if count < len(values):
                    print('[v482 verify] FAIL: 枚举 %s 值不足 %s/%s'
                          % (enum_type_id, count, len(values)))
                    ok = False
        if ok:
            print('[v482 verify] PASS')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v482 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                continue
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if count:
                print('[v482 rollback] 拒绝: 表 %s 含 %s 行数据' % (table, count))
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
        print('[v482 rollback] 回滚提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v482 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback