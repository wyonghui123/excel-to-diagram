# -*- coding: utf-8 -*-
"""v515 —— 假勤应计：工龄口径 + 取整口径（H12 / H13）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.10 H12 / H13

背景（两处「口径不可配、只能写死在算法里」）：
  1. 工龄只按 `employees.hire_date`（司龄）算。法定年假按**工龄**（参加工作日期起算），
     公司年假按**司龄**（入职日期起算），二者必须可配；`WORK_YEARS` 缺
     `work_start_date` 时回退 `hire_date`（不臆造数据）。
  2. 折算结果直接 `round(...,4)` 落台账，半天/整天假勤无法按制度取整（会出现 0.37 天）。

做法:
  ① `employees.work_start_date DATE`（可空，空 = 回退入职日期）；
  ② `absence_accrual_rules.tenure_source`（默认 SENIORITY，保持存量规则语义不变）；
  ③ `absence_accrual_rules.rounding`（默认 NONE，保持存量规则语义不变）；
  ④ 幂等注册两个枚举 `absence_tenure_source` / `absence_rounding`（与 YAML 一一对应）。

口径:
  · 存量行全部取默认值 ⇒ 升级前后算法结果逐笔一致（无行为漂移）；
  · 取整实现为**按步长向下取整**（不超发），步长由 `rounding` 决定：HALF_DAY=0.5、FULL_DAY=1；
  · 不在本迁移回填 `work_start_date`：真实参加工作日期只能由 HR 主数据提供。

幂等: 加列前先查 `PRAGMA table_info`；枚举逐 type / 逐 value 先查后插。
回滚: 枚举按本迁移注册的 2 个 type id 删除；SQLite 不支持 DROP COLUMN（列保留无害）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v515__hcm_absence_tenure_and_rounding'

EMPLOYEE_TABLE = 'employees'
RULE_TABLE = 'absence_accrual_rules'

#: 列定义与 sync_schema 生成口径逐字一致（含 CHECK）
COLUMN_DDL = (
    (EMPLOYEE_TABLE, 'work_start_date', 'work_start_date DATE'),
    (RULE_TABLE, 'tenure_source',
     "tenure_source VARCHAR(16) NOT NULL DEFAULT 'SENIORITY' "
     "CHECK (tenure_source IN ('SENIORITY', 'WORK_YEARS'))"),
    (RULE_TABLE, 'rounding',
     "rounding VARCHAR(16) NOT NULL DEFAULT 'NONE' "
     "CHECK (rounding IN ('NONE', 'HALF_DAY', 'FULL_DAY'))"),
)

#: 枚举注册（与 YAML enum_values 一一对应）
ENUMS = (
    ('absence_tenure_source', '假勤工龄口径', (
        ('SENIORITY', '司龄（按入职日期）', 'SENIORITY'),
        ('WORK_YEARS', '工龄（按参加工作日期）', 'WORK_YEARS'),
    )),
    ('absence_rounding', '假勤授予量取整口径', (
        ('NONE', '不取整', 'NONE'),
        ('HALF_DAY', '按半天取整', 'HALF_DAY'),
        ('FULL_DAY', '按整天取整', 'FULL_DAY'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()]


def _seed_enums(conn):
    if not (_has_table(conn, 'enum_types') and _has_table(conn, 'enum_values')):
        print('[v515] [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                        (enum_type_id,)).fetchone():
            print('[v515] [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('[v515] + enum_type %s' % enum_type_id)
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute('SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                            (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, datetime(\'now\'))',
                (enum_type_id, code, name, name_en, sort_order))
            print('[v515]   + enum_value %s.%s' % (enum_type_id, code))


def migrate_conn(conn):
    print('[v515] 开始: 工龄口径 + 取整口径')
    conn.execute('BEGIN')

    for table, column, ddl in COLUMN_DDL:
        if not _has_table(conn, table):
            print('[v515] [SKIP] %s 不存在' % table)
            continue
        if column in _columns(conn, table):
            print('[v515] [SKIP] %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
        print('[v515] + %s.%s' % (table, column))

    _seed_enums(conn)

    conn.commit()
    print('[v515] 完成')
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    problems = []
    for table, column, _ddl in COLUMN_DDL:
        if not _has_table(conn, table):
            continue
        if column not in _columns(conn, table):
            problems.append('%s 缺列 %s' % (table, column))
    if _has_table(conn, 'enum_types') and _has_table(conn, 'enum_values'):
        for enum_type_id, _, values in ENUMS:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                (enum_type_id,)).fetchone():
                problems.append('缺枚举类型 %s' % enum_type_id)
                continue
            count = conn.execute(
                'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchone()[0]
            if count < len(values):
                problems.append('枚举 %s 值不足 %s/%s'
                                % (enum_type_id, count, len(values)))
    if problems:
        print('[v515 verify] FAIL: ' + '; '.join(problems))
        return False
    print('[v515 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v515 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    conn.execute('BEGIN')
    if _has_table(conn, 'enum_types') and _has_table(conn, 'enum_values'):
        placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
        conn.execute('DELETE FROM enum_values WHERE enum_type_id IN (%s)'
                     % placeholders, ENUM_TYPE_IDS)
        conn.execute('DELETE FROM enum_types WHERE id IN (%s)' % placeholders,
                     ENUM_TYPE_IDS)
    conn.commit()
    print('[v515 rollback] 完成（列按 SQLite 能力保留）')
    return True


def rollback(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v515 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return rollback_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback