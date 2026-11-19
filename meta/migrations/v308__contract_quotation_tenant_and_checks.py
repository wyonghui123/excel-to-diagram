# -*- coding: utf-8 -*-
"""v308 —— 合同 / 报价表升级路径收口：tenant_id + 枚举 CHECK。

依据: docs/specs/spec-platform-metadata-completeness-2026-11-17.md
      meta/core/tenancy.py TENANT_SCOPED_TABLES（本轮补齐注册）

背景:
  `agent/w12w14` 合入的合同 / 报价对象在**存量库**上晚于
  `v286__tenant_foundation` 建表，因此：
    ① 9 张表缺 tenant_id（新建库由 generated schema 直接带列，不受影响）；
    ② sales_contracts.approval_status / sales_contract_lines.billing_method /
       measure 由手写 DDL 建列，没有列级 CHECK；
    ③ menus.page_type 的 CHECK 未包含空串（分组容器菜单）。
  补齐后 `sync_schema --check --against db` 的对应项归零。

范围:
  1. 9 张表补 tenant_id + idx_<table>_tenant + 命名唯一索引改复合键；
  2. sales_contracts / sales_contract_lines / menus 重建表补 CHECK。

幂等: 列 / CHECK / 复合索引已存在时跳过。
回滚: CHECK 仅放宽（超集），不回退；tenant_id 列保留。
"""
import re
import sqlite3
import sys
from pathlib import Path

TENANT_TABLES = (
    'purchase_contract_lines',
    'purchase_contract_schedules',
    'purchase_contracts',
    'sales_contract_lines',
    'sales_contract_schedules',
    'sales_contracts',
    'sales_quotation_conversions',
    'sales_quotation_lines',
    'sales_quotations',
)

#: 表 → {列: 允许值}（与 meta/schemas 的 enum_values 一致）
CHECKS = {
    'menus': {
        'page_type': ('object_list', 'object_detail', 'multi_object_hub',
                      'custom_page', 'dashboard', 'report', 'rule_center', ''),
    },
    'sales_contracts': {
        'approval_status': ('not_required', 'pending', 'approved', 'rejected'),
    },
    'sales_contract_lines': {
        'billing_method': ('fixed_price', 'time_and_material', 'milestone'),
        'measure': ('quantity', 'value'),
    },
}

_UNIQUE_INDEX_RE = re.compile(
    r'^\s*CREATE\s+UNIQUE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?'
    r'(["`\[]?)(\w+)\1\s+ON\s+(["`\[]?)(\w+)\3\s*\(([^)]*)\)(.*)$',
    re.IGNORECASE | re.DOTALL)
_TEXT_CONSTRAINTS = ('CONSTRAINT', 'PRIMARY', 'UNIQUE', 'CHECK', 'FOREIGN')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        'SELECT 1 FROM sqlite_master WHERE type=? AND name=?', ('table', name)
    ).fetchone() is not None


def _create_sql(conn: sqlite3.Connection, table: str):
    row = conn.execute(
        'SELECT sql FROM sqlite_master WHERE type=? AND name=?', ('table', table)
    ).fetchone()
    return row[0] if row else None


def _columns(conn: sqlite3.Connection, table: str):
    return [item[1] for item in conn.execute(
        'PRAGMA table_info("{0}")'.format(table))]


def _split_top_level(text: str):
    """按顶层逗号拆分列定义（括号 / 引号内的逗号不拆）。"""
    parts, depth, quote, start = [], 0, None, 0
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ',' and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [item.strip() for item in parts if item.strip()]


def _create_body(create_sql: str):
    """返回 (前缀含左括号, 列定义列表, 右括号及后缀)。"""
    start = create_sql.find('(')
    if start < 0:
        return None
    depth, index = 0, start
    while index < len(create_sql):
        if create_sql[index] == '(':
            depth += 1
        elif create_sql[index] == ')':
            depth -= 1
            if depth == 0:
                break
        index += 1
    return create_sql[:start + 1], _split_top_level(create_sql[start + 1:index]), create_sql[index:]


def _check_values(create_sql: str, column: str):
    match = re.search(
        r'CHECK\s*\(\s*"?{0}"?\s+IN\s*\(([^)]*)\)\s*\)'.format(re.escape(column)),
        create_sql or '', re.IGNORECASE)
    if not match:
        return None
    return {item.strip().strip("'\"") for item in match.group(1).split(',')
            if item.strip()}


def _set_check(create_sql: str, column: str, values):
    """对齐列级 CHECK。返回 (新 SQL, 是否变化)。"""
    expected = list(values)
    quoted = ', '.join("'{0}'".format(v.replace("'", "''")) for v in expected)
    clause = 'CHECK ({0} IN ({1}))'.format(column, quoted)
    pattern = re.compile(
        r'CHECK\s*\(\s*"?{0}"?\s+IN\s*\(([^)]*)\)\s*\)'.format(re.escape(column)),
        re.IGNORECASE)
    match = pattern.search(create_sql)
    if match:
        existing = {item.strip().strip("'\"")
                    for item in match.group(1).split(',') if item.strip()}
        if existing == set(expected):
            return create_sql, False
        # 保持既有值在前，避免历史脏值被新 CHECK 拒绝
        merged = list(existing) + [v for v in expected if v not in existing]
        quoted = ', '.join("'{0}'".format(v.replace("'", "''")) for v in merged)
        clause = 'CHECK ({0} IN ({1}))'.format(column, quoted)
        return create_sql[:match.start()] + clause + create_sql[match.end():], True
    body = _create_body(create_sql)
    if not body:
        return create_sql, False
    prefix, definitions, suffix = body
    changed = False
    updated = []
    for definition in definitions:
        name = re.split(r'\s+', definition.strip(), maxsplit=1)[0]
        name = name.strip('"`[]')
        if (name == column and not any(
                definition.upper().lstrip().startswith(token)
                for token in _TEXT_CONSTRAINTS)):
            definition = definition.rstrip() + ' ' + clause
            changed = True
        updated.append(definition)
    if not changed:
        return create_sql, False
    return prefix + ','.join(updated) + suffix, True


def _rename_create(create_sql: str, table: str, target: str) -> str:
    return re.sub(
        r'(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(["\[]?){0}(["\]]?)'.format(
            re.escape(table)),
        r'\g<1>{0}'.format(target), create_sql, count=1, flags=re.IGNORECASE)


def _rebuild_table(conn: sqlite3.Connection, table: str, new_sql: str) -> None:
    """SQLite 表重建：保留索引 / 触发器 / 引用视图。"""
    temp = '{0}__v308'.format(table)
    index_sqls = [item[0] for item in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    views = [
        (item[0], item[1]) for item in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")
        if re.search(r'\b{0}\b'.format(re.escape(table)), item[1], re.IGNORECASE)
    ]
    columns = _columns(conn, table)
    col_list = ', '.join('"{0}"'.format(name) for name in columns)
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        for name, _sql in views:
            conn.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        conn.execute('DROP TABLE IF EXISTS "{0}"'.format(temp))
        conn.execute(_rename_create(new_sql, table, temp))
        conn.execute('INSERT INTO "{0}" ({1}) SELECT {1} FROM "{2}"'.format(
            temp, col_list, table))
        conn.execute('DROP TABLE "{0}"'.format(table))
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(temp, table))
        for sql in index_sqls:
            conn.execute(sql)
        for _name, sql in views:
            conn.execute(sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] {0}'.format(table))


def _align_checks(conn: sqlite3.Connection, table: str, checks) -> None:
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 {0} 不存在'.format(table))
        return
    sql = _create_sql(conn, table)
    changed = False
    for column, values in checks.items():
        sql, edited = _set_check(sql, column, values)
        if edited:
            changed = True
            print('  - [CHECK] {0}.{1} = {2}'.format(table, column, list(values)))
    if changed:
        _rebuild_table(conn, table, sql)


def _ensure_tenant(conn: sqlite3.Connection, table: str) -> None:
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 {0} 不存在'.format(table))
        return
    if 'tenant_id' not in _columns(conn, table):
        conn.execute('ALTER TABLE "{0}" ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1'
                     .format(table))
        print('  - [ADD] {0}.tenant_id'.format(table))
    conn.execute('CREATE INDEX IF NOT EXISTS idx_{0}_tenant ON "{0}"(tenant_id)'
                 .format(table))


def _composite_unique(conn: sqlite3.Connection, table: str) -> None:
    """命名唯一索引改复合键 (tenant_id, 原列)，保留 WHERE 部分。"""
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()
    for name, sql in rows:
        match = _UNIQUE_INDEX_RE.match(sql)
        if not match:
            continue
        columns = match.group(5)
        first = columns.split(',')[0].strip().strip('"`[]').lower()
        if first == 'tenant_id':
            continue
        conn.execute('DROP INDEX IF EXISTS "{0}"'.format(name))
        conn.execute('CREATE UNIQUE INDEX "{0}" ON "{1}"(tenant_id, {2}){3}'.format(
            name, table, columns, match.group(6)))
        print('  - [UNIQ] {0} → (tenant_id, {1})'.format(name, columns))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print('[v308] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v308] 开始: 合同/报价表 tenant_id + 枚举 CHECK')
        for table, checks in CHECKS.items():
            _align_checks(conn, table, checks)
        for table in TENANT_TABLES:
            _ensure_tenant(conn, table)
        for table in TENANT_TABLES:
            _composite_unique(conn, table)
        conn.commit()
        print('[v308] 迁移提交完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[v308] 失败: {0}'.format(error))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v308 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        problems = []
        for table in TENANT_TABLES:
            if not _table_exists(conn, table):
                problems.append('{0} 表缺失'.format(table))
                continue
            if 'tenant_id' not in _columns(conn, table):
                problems.append('{0}.tenant_id 缺失'.format(table))
        for table, checks in CHECKS.items():
            if not _table_exists(conn, table):
                continue
            sql = _create_sql(conn, table)
            for column, values in checks.items():
                existing = _check_values(sql, column)
                if existing is None or not set(values).issubset(existing):
                    problems.append('{0}.{1} CHECK 缺值'.format(table, column))
        if problems:
            print('[v308 verify] FAIL: ' + '; '.join(problems))
            return False
        print('[v308 verify] OK')
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v308__contract_quotation_tenant_and_checks.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
