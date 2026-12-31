# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写迁移前基线 DDL（无 DML）。
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT / PRAGMA / sqlite_master，由兼容层翻译到 PG
"""[v5.45 T4] 迁移幂等矩阵（参数化试点）

背景：`test_重复执行幂等` 在 21 个文件里各写一遍、`test_migrate_is_idempotent`
19 个、`test_回滚再迁移` 8 个，断言模式高度同构（跑两遍迁移 → 结构/行数不变），
但每个文件都为「准备工作」重复维护一套 `_make_db` + PRAGMA 查询。

本文件只收敛**幂等断言本身**：一份基线库 + 一个通用快照函数 + 参数化的
`migrate → 快照 → migrate → 快照` 对比。各文件原有的结构断言（列/索引/枚举值/
回滚语义）仍留在各自文件里——DDL 是被测对象，不为了合并而删除。

试点覆盖三类迁移形态：
- v494：既有表 `ALTER TABLE ADD COLUMN` + 唯一索引 + 新枚举（改结构不改行数）
- v548：新建 3 表 + 2 个状态枚举 + 4 个动作权限码（纯新增）
- v547：只播种 permissions（纯 DML，最容易重复插入）

新增试点的方式：在 `PILOTS` 里追加 `pytest.param(模块, id=...)`，并确认
`BASELINE_DDL` 已覆盖该迁移所需的「迁移前」真实结构（缺表时迁移会静默跳过，
那样矩阵只会验证 no-op，等于假绿）。
"""

import pytest

from meta.migrations import v494__hcm_time_sync as v494
from meta.migrations import v547__hcm_benefit_action_permissions as v547
from meta.migrations import v548__hcm_payroll_result_payslip as v548
from meta.tests.test_db_support import new_compat_conn

#: 三个试点各自的「迁移前结构」并集。多出来的表对其它试点无副作用，
#: 但能保证每个试点都真正执行 DDL 而不是被 `_has_table` 守卫跳过。
BASELINE_DDL = (
    '''CREATE TABLE time_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        work_date DATE NOT NULL,
        resource_id INTEGER NOT NULL,
        minutes INTEGER NOT NULL,
        project_task_id INTEGER,
        work_order_id INTEGER,
        work_order_operation_id INTEGER,
        resource_assignment_id INTEGER,
        entry_type VARCHAR(20) NOT NULL DEFAULT 'manual',
        billable INTEGER NOT NULL DEFAULT 1,
        labor_type VARCHAR(20) NOT NULL DEFAULT 'work',
        note VARCHAR(200),
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )''',
    'CREATE INDEX idx_time_entry_resource_date ON time_entries(resource_id, work_date)',
    '''CREATE TABLE enum_types (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, mutability TEXT,
        dimension_schema TEXT, description TEXT, created_at DATETIME
    )''',
    '''CREATE TABLE enum_values (
        enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
        sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
        created_at DATETIME
    )''',
    '''CREATE TABLE permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(200) UNIQUE NOT NULL,
        name VARCHAR(200) NOT NULL,
        resource_type VARCHAR(200),
        action VARCHAR(200),
        description TEXT
    )''',
)

PILOTS = (
    pytest.param(v494, id='v494-加列索引枚举'),
    pytest.param(v548, id='v548-建表枚举权限码'),
    pytest.param(v547, id='v547-纯权限码播种'),
)


def _prepare_db(tmp_path):
    """按 BASELINE_DDL 建迁移前基线库（不播种业务行，幂等只关心结构与行数变化）。"""
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in BASELINE_DDL:
        conn.execute(ddl)
    conn.commit()
    return conn


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _snapshot(conn):
    """结构与行数快照：表 / 列定义 / 索引名 / 每表行数。"""
    tables = [row[0] for row in _q(
        conn,
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    columns = {}
    indexes = {}
    counts = {}
    for table in tables:
        # 取 PRAGMA 完整行（cid/name/type/notnull/dflt_value/pk），列类型漂移也能被发现
        columns[table] = [tuple(row) for row in _q(conn, 'PRAGMA table_info("%s")' % table)]
        indexes[table] = sorted(row[1] for row in _q(conn, 'PRAGMA index_list("%s")' % table))
        counts[table] = _q(conn, 'SELECT COUNT(*) FROM "%s"' % table)[0][0]
    return {'tables': tables, 'columns': columns, 'indexes': indexes, 'counts': counts}


@pytest.mark.parametrize('migration', PILOTS)
def test_迁移重复执行不改变最终状态(migration, tmp_path):
    """migrate 两遍：第二遍必须是完全 no-op（结构、索引、行数全不变）。"""
    conn = _prepare_db(tmp_path)
    try:
        assert migration.migrate_conn(conn) is True
        conn.commit()
        first = _snapshot(conn)

        assert migration.migrate_conn(conn) is True
        conn.commit()
        second = _snapshot(conn)

        assert second['tables'] == first['tables']
        assert second['columns'] == first['columns']
        assert second['indexes'] == first['indexes']
        assert second['counts'] == first['counts']
        assert migration.verify_conn(conn) is True
    finally:
        conn.close()