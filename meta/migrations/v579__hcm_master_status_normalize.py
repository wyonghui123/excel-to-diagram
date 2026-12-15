# -*- coding: utf-8 -*-
"""v579 —— 主数据状态统一为小写 active / inactive（B1 领域规则归位）。

背景：`meta/config/bo_capabilities.yaml` 主数据类型约束 `allowed_status_values`
只允许 active/inactive。以下对象历史状态值为大写 ACTIVE/INACTIVE 或 retired，
2026-12-15 起 YAML 声明统一为小写两态，本迁移同步存量库：

  1. 重建相关表（SQLite 无法修改 CHECK / DEFAULT），状态 CHECK 与默认值改小写；
  2. 存量 status 归一：active/ACTIVE→active，inactive/INACTIVE/retired→inactive；
  3. 复用枚举字典同步归一（active_status / compliance_def_status /
     qualification_def_status / hcm_job_master_status / hcm_position_status）。

幂等：DDL 已为小写两态时跳过重建；enum_values 以 UPDATE 幂等执行。
"""
import re
import sqlite3

MIGRATION_NAME = 'v579__hcm_master_status_normalize'

#: 表 → 枚举 type id
TABLES = {
    'absence_reasons': 'active_status',
    'absence_types': 'active_status',
    'attendance_punch_rules': 'active_status',
    'benefit_coverage_rules': 'active_status',
    'benefit_eligibility_profiles': 'active_status',
    'benefit_enrollment_dependents': 'active_status',
    'benefit_groups': 'active_status',
    'benefit_options': 'active_status',
    'benefit_plan_years': 'active_status',
    'benefit_plans': 'active_status',
    'benefit_programs': 'active_status',
    'benefit_rates': 'active_status',
    'compliance_defs': 'compliance_def_status',
    'employee_payroll_profiles': 'active_status',
    'payroll_export_profiles': 'active_status',
    'payroll_items': 'active_status',
    'qualification_defs': 'qualification_def_status',
    'social_insurance_cities': 'active_status',
    'rating_scales': 'active_status',
    'job_family': 'hcm_job_master_status',
    'job_grade': 'hcm_job_master_status',
    'position': 'hcm_position_status',
}

#: 枚举 code 归一映射
ENUM_CODE_MAP = {
    'ACTIVE': 'active',
    'INACTIVE': 'inactive',
    'retired': 'inactive',
}

STATUS_CHECK_RE = re.compile(r"(CHECK\s*\(\s*status\s+IN\s*\()([^)]*)(\)\s*\))",
                             re.IGNORECASE)


def _needs_normalize(sql):
    if not sql:
        return False
    if re.search(r"(?i)(DEFAULT\s+)'(ACTIVE|INACTIVE|retired)'", sql):
        return True
    for match in STATUS_CHECK_RE.finditer(sql):
        for code in re.findall(r"'([^']*)'", match.group(2)):
            if code != code.lower() or code == 'retired':
                return True
    return False


def _new_sql(sql):
    def _normalize_check(match):
        codes = re.findall(r"'([^']*)'", match.group(2))
        normalized = []
        for code in codes:
            value = ENUM_CODE_MAP.get(code, code.lower())
            if value not in normalized:
                normalized.append(value)
        return match.group(1) + ', '.join("'%s'" % v for v in normalized) + match.group(3)

    new_sql = STATUS_CHECK_RE.sub(_normalize_check, sql, count=1)
    new_sql = re.sub(
        r"(status\s+VARCHAR\(\d+\)\s+NOT NULL\s+DEFAULT\s+)'([^']+)'",
        lambda m: m.group(1) + "'" + ENUM_CODE_MAP.get(m.group(2), m.group(2).lower()) + "'",
        new_sql, count=1, flags=re.IGNORECASE)
    return new_sql


def _table_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row[0] if row else ''


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        print('[v579] 开始: 主数据状态归一为 active/inactive')
        rebuilt = []
        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        for table in TABLES:
            sql = _table_sql(conn, table)
            if not sql:
                print('[v579] [SKIP] 表不存在: %s' % table)
                continue
            if not _needs_normalize(sql):
                continue
            cols = [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]
            indexes = [row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' "
                "AND tbl_name=? AND sql IS NOT NULL", (table,))]
            col_list = ', '.join('"%s"' % c for c in cols)
            select_exprs = []
            for c in cols:
                if c == 'status':
                    select_exprs.append(
                        "CASE WHEN lower(status)='retired' THEN 'inactive' "
                        "ELSE lower(status) END")
                else:
                    select_exprs.append('"%s"' % c)
            old_name = '%s_v579_old' % table
            conn.execute('ALTER TABLE %s RENAME TO %s' % (table, old_name))
            conn.execute(_new_sql(sql))
            conn.execute(
                'INSERT INTO %s (%s) SELECT %s FROM %s'
                % (table, col_list, ', '.join(select_exprs), old_name))
            conn.execute('DROP TABLE %s' % old_name)
            for index_sql in indexes:
                conn.execute(index_sql)
            rebuilt.append(table)
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            for enum_id in sorted(set(TABLES.values())):
                for old, new in ENUM_CODE_MAP.items():
                    conn.execute(
                        'UPDATE enum_values SET code = ? '
                        'WHERE enum_type_id = ? AND code = ?', (new, enum_id, old))
        conn.commit()
        print('[v579] 完成: 重建 %d 张表 %s' % (len(rebuilt), ', '.join(rebuilt)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table = %d' % int(prev_legacy))
        conn.execute('PRAGMA foreign_keys=ON')
        conn.close()


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        bad = []
        for table in TABLES:
            sql = _table_sql(conn, table)
            if _needs_normalize(sql):
                bad.append('%s 状态 CHECK/DEFAULT 仍非小写两态' % table)
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            for enum_id in sorted(set(TABLES.values())):
                rows = conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=? '
                    "AND code IN ('ACTIVE','INACTIVE','retired')", (enum_id,)).fetchall()
                if rows:
                    bad.append('%s enum_values 仍有旧值: %s'
                               % (enum_id, [r[0] for r in rows[:3]]))
        if bad:
            print('[v579 verify] [FAIL] ' + '; '.join(bad))
            return False
        print('[v579 verify] [OK]')
        return True
    finally:
        conn.close()
