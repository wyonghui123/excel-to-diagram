# -*- coding: utf-8 -*-
"""v526 —— HCM 计件计量：元数据底座（枚举字典 + 控制参数）。

依据:
  docs/specs/spec-hcm-piece-rate-2026-12-11.md §12.8.2（枚举登记 / 参数登记）
  §12.8.4 T5（元数据底座）

范围:
  0. `control_parameter_defs.domain` 的列级 CHECK 追加 `hcm`（否则第 3 段
     插入 domain='hcm' 的参数会 IntegrityError：CHECK constraint failed。
     存量库无法 ADD CONSTRAINT，照 v266 的做法整表重建，只替换 domain 子句）。
  1. 新增枚举字典（后续批次落列时 yaml 直接引用，不在本迁移建列）:
       piece_rate_price_origin  RULE / INPUT          → T8 单价来源
       piece_rate_warning_code  PIECE_*（7 码）        → T10 稽核预警码
  2. 既有枚举字典追加值（代码常量只引用）:
       piece_rate_source  + RETRO                     → T9 补发
       payroll_item_code  + ATT_PIECE_OT_PREMIUM / ATT_PIECE_RATE_RETRO → T7 / T9
  3. 控制参数 5 条（domain=hcm）:
       attendance_piece_ot_mode              string   UNIT_PRICE_ADJUST
       attendance_piece_min_hourly_wage      decimal  0
       attendance_piece_spike_factor         decimal  3
       attendance_piece_spike_min_qty        decimal  20
       attendance_piece_spike_window_days    int      30

参数域口径:
  hcm 为本轮新增域（control_parameter_def.yaml 的 domain 枚举已同步追加）。
  注意 v525（资质复审）落的是 domain='platform'：那是"平台级政策"的历史口径；
  计件参数属人力业务域，按 §12.8.2 用 hcm，读取走
  `meta/core/parameter_reader.read_parameter(ds, code, default)`（按 code 解析，
  不按域过滤，故两类域值可共存）。

列级 CHECK 说明（本批不做）:
  piece_rate_source（piece_rate_records.source_type）与
  payroll_item_code（attendance_payroll_input_lines.item_code）在存量库里带
  列级 CHECK，追加枚举值需重建表。SQLite 无法 ADD CONSTRAINT，故本批只登记
  字典行；yaml enum_values 与 CHECK 重建随消费者批次（T7 / T9）一起落地，
  避免"无消费者的 DDL 变更"提前动存量表。

幂等: 枚举按 (enum_type_id, code)、参数按 (tenant_id, code) 判重，重复执行打印 [SKIP]。
回滚: 删除本迁移新增的枚举值/枚举类型/参数定义（及其取值覆盖）。
"""

import re
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    check_in_values,
    extend_check_constraint,
    has_table,
    table_sql,
)

MIGRATION_NAME = 'v526__hcm_piece_rate_metadata_base'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PARAM_TABLE = 'control_parameter_defs'
VALUE_TABLE = 'control_parameter_values'
TENANT_ID = 1

#: control_parameter_defs.domain 的目标值域（与 control_parameter_def.yaml 枚举一致）
DOMAIN_VALUES = ('sales', 'procurement', 'inventory', 'tolerance', 'platform',
                 'demand', 'billing', 'document', 'hcm')
#: 本迁移之前的值域（回滚目标）
DOMAIN_VALUES_LEGACY = DOMAIN_VALUES[:-1]

_DOMAIN_CHECK_RE = re.compile(
    r"CHECK\s*\(\s*[\"`\[]?domain[\"`\]]?\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE)

#: 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('piece_rate_price_origin', '计件单价来源', (
        ('RULE', '规则解析', 'RULE'),
        ('INPUT', '手工录入', 'INPUT'),
    )),
    ('piece_rate_warning_code', '计件稽核预警码', (
        ('PIECE_QTY_EXCEEDS_ASSIGNED', '报工超应完成量', 'PIECE_QTY_EXCEEDS_ASSIGNED'),
        ('PIECE_RATE_BELOW_MIN_WAGE', '计件折算工资低于最低工资', 'PIECE_RATE_BELOW_MIN_WAGE'),
        ('PIECE_RULE_AMBIGUOUS', '计件规则歧义', 'PIECE_RULE_AMBIGUOUS'),
        ('PIECE_QTY_SPIKE', '计件产量突增', 'PIECE_QTY_SPIKE'),
        ('PIECE_DUP_PROCESS', '同工序重复计件', 'PIECE_DUP_PROCESS'),
        ('PIECE_QTY_MISMATCH_OPERATION', '产量与工序确认量不一致', 'PIECE_QTY_MISMATCH_OPERATION'),
        ('PIECE_OT_RATE_MISSING', '加班倍率未配置', 'PIECE_OT_RATE_MISSING'),
    )),
)

#: 既有枚举类型追加值: (enum_type_id, ((code, name, name_en), ...))
EXTRA_ENUM_VALUES = (
    ('piece_rate_source', (
        ('RETRO', '补发', 'RETRO'),
    )),
    ('payroll_item_code', (
        ('ATT_PIECE_OT_PREMIUM', '计件加班加成', 'ATT_PIECE_OT_PREMIUM'),
        ('ATT_PIECE_RATE_RETRO', '计件工资补发', 'ATT_PIECE_RATE_RETRO'),
    )),
)

#: (code, name, domain, value_type, default_value, description)
PARAMS = (
    (
        'attendance_piece_ot_mode', '计件加班计薪口径',
        'hcm', 'string', 'UNIT_PRICE_ADJUST',
        '计件加班计薪口径：UNIT_PRICE_ADJUST=按件单价倍数（默认）；'
        'HOURLY_RATE=按小时工资倍数（原口径，回滚开关）',
    ),
    (
        'attendance_piece_min_hourly_wage', '计件最低小时工资',
        'hcm', 'decimal', '0',
        '计件折算小时工资下限（元/小时）；缺失或 ≤0 时不预警（禁止代码常量）',
    ),
    (
        'attendance_piece_spike_factor', '计件突增倍数阈值',
        'hcm', 'decimal', '3',
        '单日单工序产量超过窗口日均的倍数阈值，命中记 PIECE_QTY_SPIKE',
    ),
    (
        'attendance_piece_spike_min_qty', '计件突增最小产量',
        'hcm', 'decimal', '20',
        '突增判定最小产量门槛（件），低于该值不判突增',
    ),
    (
        'attendance_piece_spike_window_days', '计件突增回看窗口（天）',
        'hcm', 'int', '30',
        '突增基准日均的回看天数',
    ),
)

PARAM_CODES = tuple(param[0] for param in PARAMS)


def _has_table(conn, name):
    return has_table(conn, name)


def _table_sql(conn, table):
    return table_sql(conn, table) or None


def _check_values(conn, table):
    """读取 domain 列 CHECK 的取值集合；无 CHECK 时返回 []，表不存在返回 None。"""
    if not _has_table(conn, table):
        return None
    values = check_in_values(conn, table, 'domain')
    return list(values) if values else []


def _rebuild_domain_check(conn, table, values):
    """把 domain 列 CHECK 替换为给定取值集合；返回是否发生重建（照 v266）。"""
    sql = _table_sql(conn, table)
    if not sql:
        return False
    match = _DOMAIN_CHECK_RE.search(sql)
    if not match:
        raise RuntimeError(
            '{0}.domain 缺少 CHECK 子句，请人工确认'.format(table))

    quoted = ', '.join("'" + value.replace("'", "''") + "'" for value in values)
    new_sql = (sql[:match.start()]
               + 'CHECK (domain IN ({0}))'.format(quoted)
               + sql[match.end():])

    new_table = table + '__new'
    create_new, replaced = re.subn(
        r'^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["`\[]?'
        + re.escape(table) + r'["`\]]?',
        lambda mo: mo.group(1) + new_table,
        new_sql, count=1, flags=re.IGNORECASE)
    if not replaced:
        raise RuntimeError('无法改写 CREATE TABLE 语句: {0}'.format(table))

    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    view_sqls = [
        (row[0], row[1]) for row in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")
        if re.search(r'\b{0}\b'.format(re.escape(table)), row[1], re.IGNORECASE)
    ]

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN')
        for name, _sql in view_sqls:
            conn.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        conn.execute(create_new)
        conn.execute('INSERT INTO "{0}" SELECT * FROM "{1}"'.format(new_table, table))
        conn.execute('DROP TABLE "{0}"'.format(table))
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(new_table, table))
        for sql_text in index_sqls:
            conn.execute(sql_text)
        for _name, sql_text in view_sqls:
            conn.execute(sql_text)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    return True


def _do_domain_check(conn, values):
    """把 domain CHECK 对齐到 values；已一致时不改动（幂等）。"""
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在' % PARAM_TABLE)
        return False
    current = _check_values(conn, PARAM_TABLE)
    if set(current or []) == set(values):
        print('  - [SKIP] domain CHECK 已含 %s' % (set(values) - set(current or [])))
        return False
    print('  · domain CHECK: %s -> %s' % (current, list(values)))
    if getattr(conn, 'is_pg_shim', False):
        return extend_check_constraint(conn, PARAM_TABLE, 'domain', values)
    return _rebuild_domain_check(conn, PARAM_TABLE, values)


def _insert_enum_type(conn, enum_type_id, enum_type_name):
    if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
        print('  - [SKIP] enum_type %s' % enum_type_id)
        return
    conn.execute(
        'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
        "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
        "datetime('now'))" % ENUM_TYPE_TABLE,
        (enum_type_id, enum_type_name, enum_type_name))
    print('  + INSERT enum_type %s' % enum_type_id)


def _append_enum_values(conn, enum_type_id, values):
    """按 code 判重追加枚举值；sort_order 续接该类型当前最大值。"""
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code)).fetchone():
            print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
            "datetime('now'))" % ENUM_VALUE_TABLE,
            (enum_type_id, code, name, name_en, sort_order))
        print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        _insert_enum_type(conn, enum_type_id, enum_type_name)
        _append_enum_values(conn, enum_type_id, values)
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                            (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s 不存在' % enum_type_id)
            continue
        _append_enum_values(conn, enum_type_id, values)


def _param_id(conn, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
        (TENANT_ID, code)).fetchone()
    return row[0] if row else None


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        existing = _param_id(conn, code)
        if existing:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, existing))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, status, '
            'description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description, TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def migrate_conn(conn):
    _do_domain_check(conn, DOMAIN_VALUES)
    _do_enums(conn)
    _do_params(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v526] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v526] 开始: 计件枚举字典 + 控制参数')
        # ① domain CHECK 重建须独占事务（内部 BEGIN/COMMIT）
        _do_domain_check(conn, DOMAIN_VALUES)
        # ② 枚举字典 + 参数定义同事务
        conn.execute('BEGIN IMMEDIATE')
        _do_enums(conn)
        _do_params(conn)
        conn.commit()
        print('[v526] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    current_domains = _check_values(conn, PARAM_TABLE)
    if current_domains is None:
        problems.append('表 %s 缺失' % PARAM_TABLE)
    else:
        missing = [v for v in DOMAIN_VALUES if v not in current_domains]
        if missing:
            problems.append('domain CHECK 缺值 %s' % missing)
    for enum_type_id, _name, values in NEW_ENUMS:
        for code, _label, _en in values:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code)).fetchone():
                problems.append('%s.%s 缺失' % (enum_type_id, code))
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        for code, _label, _en in values:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code)).fetchone():
                problems.append('%s.%s 缺失' % (enum_type_id, code))
    for code, _name, domain, _value_type, default_value, _desc in PARAMS:
        row = conn.execute(
            'SELECT domain, default_value, status FROM %s '
            'WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if not row:
            problems.append('参数 %s 缺失' % code)
            continue
        if row[0] != domain:
            problems.append('参数 %s 域不符（实际 %s）' % (code, row[0]))
        if str(row[1]) != default_value:
            problems.append('参数 %s 默认值不符（实际 %s）' % (code, row[1]))
        if row[2] != 'active':
            problems.append('参数 %s 未启用' % code)
    if problems:
        print('[v526 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v526 verify] OK: %d 个枚举字典 + %d 个控制参数'
          % (len(NEW_ENUMS), len(PARAMS)))
    return True


def verify(db_path):
    """校验枚举值/参数落地完整（只读，不提交事务）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v526 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if _has_table(conn, VALUE_TABLE):
        for code in PARAM_CODES:
            conn.execute(
                'DELETE FROM %s WHERE control_parameter_id IN '
                '(SELECT id FROM %s WHERE tenant_id=? AND code=?)'
                % (VALUE_TABLE, PARAM_TABLE), (TENANT_ID, code))
    if _has_table(conn, PARAM_TABLE):
        for code in PARAM_CODES:
            conn.execute(
                'DELETE FROM %s WHERE tenant_id=? AND code=?'
                % PARAM_TABLE, (TENANT_ID, code))
    _do_domain_check(conn, DOMAIN_VALUES_LEGACY)
    for enum_type_id, _name, values in NEW_ENUMS:
        for code, _label, _en in values:
            conn.execute(
                'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code))
        conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE, (enum_type_id,))
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        for code, _label, _en in values:
            conn.execute(
                'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code))
    return True


def rollback(db_path):
    """删除本迁移新增的枚举值/枚举类型/参数定义（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v526 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        # ① 先删 hcm 参数行（否则 CHECK 收窄会校验失败），再收窄 domain CHECK
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, VALUE_TABLE):
            for code in PARAM_CODES:
                conn.execute(
                    'DELETE FROM %s WHERE control_parameter_id IN '
                    '(SELECT id FROM %s WHERE tenant_id=? AND code=?)'
                    % (VALUE_TABLE, PARAM_TABLE), (TENANT_ID, code))
        if _has_table(conn, PARAM_TABLE):
            for code in PARAM_CODES:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id=? AND code=?'
                    % PARAM_TABLE, (TENANT_ID, code))
        conn.commit()
        _do_domain_check(conn, DOMAIN_VALUES_LEGACY)
        # ② 删除枚举字典行
        conn.execute('BEGIN IMMEDIATE')
        for enum_type_id, _name, values in NEW_ENUMS:
            for code, _label, _en in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code))
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE, (enum_type_id,))
        for enum_type_id, values in EXTRA_ENUM_VALUES:
            for code, _label, _en in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code))
        conn.commit()
        print('[v526 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)
    verify(target)