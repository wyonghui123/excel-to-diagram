"""
DimensionScopeEngine 测试辅助 (Plan B C3 fix)
=============================================

提供 unit-test 用的 in-memory schema + 数据种子辅助函数.
DDL + DML 集中在此 (位于 factories/ 目录, conftest 自动白名单).
"""
import os
import sqlite3
import tempfile
from typing import Iterator

import sys
from pathlib import Path
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


class _MockDS:
    """最小 DS 包装: cursor 每次自动 commit, 并暴露 db_path 供复用临时库的使用方."""

    def __init__(self, connection, db_path=None):
        self._conn = connection
        self.db_path = db_path

    def execute(self, sql, params=None):
        cursor = self._conn.cursor()
        if params:
            cursor.execute(sql, params)
        else:
            cursor.execute(sql)
        self._conn.commit()
        return cursor

    def commit(self):
        self._conn.commit()


def make_dim_scope_engine_ds() -> Iterator[object]:
    """创建临时 SQLite DB + DS wrapper, 含 permission_set_dimension_scopes + menus.

    Yields:
        DS-like wrapper (cursor 自动 commit).
    """
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_path = db_file.name
    db_file.close()
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._dimension_scope_engine_helpers')
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS permission_set_dimension_scopes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            dimension_code TEXT NOT NULL,
            dimension_values TEXT,
            inherit_children INTEGER DEFAULT 1,
            scope_mode VARCHAR(20) DEFAULT 'include'
        );
        CREATE TABLE IF NOT EXISTS menus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code TEXT UNIQUE NOT NULL,
            menu_name TEXT,
            parent_menu TEXT,
            primary_object_type TEXT,
            object_types TEXT,
            auto_generated INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            show_in_sidebar INTEGER DEFAULT 1,
            required_permissions TEXT
        );
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT
        );
        CREATE TABLE IF NOT EXISTS versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT,
            product_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT,
            version_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS sub_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT,
            domain_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS service_modules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT,
            sub_domain_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS business_objects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            code TEXT,
            service_module_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS orgs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            parent_id INTEGER
        );
    """)
    conn.commit()

    try:
        yield _MockDS(conn, db_path)
    finally:
        conn.close()
        os.unlink(db_path)


def make_runtime_resolver_ds() -> Iterator[object]:
    """[FIX 2026-11-07] RuntimeDimensionResolver 专用临时库.

    继承历史用例的数据拓扑 (permission_set_id=999, user_id=1):
      - org_members / org_permission_sets: 用户 → permission_set 链路
      - permission_set_dimension_scopes: 含 bo_id, 支持 BO 级覆盖

    Yields:
        _MockDS (暴露 db_path, 可直接传给 RuntimeDimensionResolver).
    """
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_path = db_file.name
    db_file.close()
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._dimension_scope_engine_helpers')
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL
        );
        CREATE TABLE org_permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL,
            permission_set_id INTEGER NOT NULL
        );
        CREATE TABLE permission_set_dimension_scopes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            dimension_code TEXT NOT NULL,
            dimension_values TEXT,
            inherit_children INTEGER DEFAULT 1,
            scope_mode VARCHAR(20) DEFAULT 'include',
            bo_id VARCHAR(50) NULL
        );
        INSERT INTO org_members (org_id, user_id) VALUES (10, 1);
        INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (10, 999);
        INSERT INTO permission_set_dimension_scopes
            (permission_set_id, dimension_code, dimension_values, inherit_children, scope_mode, bo_id)
        VALUES
            (999, 'domain', '[1, 2, 3]', 1, 'include', NULL),
            (999, 'product', '[1]', 1, 'include', NULL),
            (999, 'sub_domain', '[100, 200]', 1, 'include', 'sub_domain');
    """)
    conn.commit()

    try:
        yield _MockDS(conn, db_path)
    finally:
        conn.close()
        os.unlink(db_path)


def seed_basic_scope(ds) -> None:
    """种子数据: permission_set_id=1, dimension=product, value=[1]."""
    import json
    ds.execute(
        "INSERT INTO permission_set_dimension_scopes (permission_set_id, dimension_code, dimension_values, inherit_children) VALUES (?, ?, ?, ?)",
        [1, 'product', json.dumps([1]), 1]
    )
    ds.execute(
        "INSERT INTO products (name, code) VALUES (?, ?)",
        ['Product1', 'P1']
    )


def seed_org_tree(ds) -> None:
    """种子: orgs 自引用树 + 防环用例 (P4-Org-01 org 维度子树展开).

    干净树: 1(根) → 2 → 3; 1 → 4 → 5
    防环环: 101 → 102 → 103 → 104 → 101 (BFS 必须终止且全覆盖)
    """
    rows = [
        (1, '总部', None),
        (2, '供应链事业部', 1),
        (3, '采购部', 2),
        (4, '财务事业部', 1),
        (5, '应付组', 4),
        (101, '环A', 104),
        (102, '环B', 101),
        (103, '环C', 102),
        (104, '环D', 103),
    ]
    for org_id, name, parent_id in rows:
        ds.execute(
            "INSERT INTO orgs (id, name, parent_id) VALUES (?, ?, ?)",
            [org_id, name, parent_id],
        )


def seed_territory_tree(ds) -> None:
    """种子: territories 自引用树 + 防环用例 (TER-M4 territory 维度子树展开).

    干净树: 1(华东) → 2(上海) → 3(浦东); 1 → 4(江苏)
    防环环: 201 → 202 → 203 → 201 (BFS 必须终止且全覆盖)
    """
    ds.execute(
        "CREATE TABLE IF NOT EXISTS territories ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "code TEXT, name TEXT, parent_id INTEGER)"
    )
    rows = [
        (1, 'CN-EAST', '华东', None),
        (2, 'CN-EAST-SH', '上海', 1),
        (3, 'CN-EAST-SH-PD', '浦东', 2),
        (4, 'CN-EAST-JS', '江苏', 1),
        (201, 'LOOP-A', '环A', 203),
        (202, 'LOOP-B', '环B', 201),
        (203, 'LOOP-C', '环C', 202),
    ]
    for territory_id, code, name, parent_id in rows:
        ds.execute(
            "INSERT INTO territories (id, code, name, parent_id) "
            "VALUES (?, ?, ?, ?)",
            [territory_id, code, name, parent_id],
        )


def seed_position_tree(ds) -> None:
    """种子: position 汇报树（Q12 M3-1b position 只读维度子树展开）.

    干净树: 1(CEO) → 2(VP-ENG) → 3(Director); 1 → 4(VP-FIN)
    自引用字段: reports_to_position_id（YAML parent_field）
    """
    ds.execute(
        "CREATE TABLE IF NOT EXISTS position ("
        "id INTEGER PRIMARY KEY, title TEXT, reports_to_position_id INTEGER)"
    )
    rows = [
        (1, 'CEO', None),
        (2, 'VP-ENG', 1),
        (3, 'Director', 2),
        (4, 'VP-FIN', 1),
    ]
    for pid, title, parent in rows:
        ds.execute(
            "INSERT INTO position (id, title, reports_to_position_id) "
            "VALUES (?, ?, ?)",
            [pid, title, parent],
        )


def seed_v101_upward_expansion(ds) -> None:
    """种子: ps=1803, version=[2,11,12] (复刻 v1.0.1 向上/向下展开测试拓扑).

    拓扑: product 1
          ├─ version 2  → domain 64 → sub_domain 301
          ├─ version 11 → domain 70 → sub_domain 302
          └─ version 12 → domain 88
    期望: version=id IN(2,11,12); domain=version_id IN(2,11,12);
          sub_domain=domain_id IN(64,70,88); product=id 1 (向上反查)
    """
    import json
    ds.execute("INSERT INTO products (id, name, code) VALUES (?, ?, ?)",
               [1, 'P', 'P1'])
    for vid in (2, 11, 12):
        ds.execute(
            "INSERT INTO versions (id, name, code, product_id) VALUES (?, ?, ?, ?)",
            [vid, f'v{vid}', f'v{vid}', 1])
    for did, code, vid in [(64, 'SCM', 2), (70, 'FIN', 11), (88, 'HR', 12)]:
        ds.execute(
            "INSERT INTO domains (id, name, code, version_id) VALUES (?, ?, ?, ?)",
            [did, code, code, vid])
    for sid, code, did in [(301, 'PL', 64), (302, 'PUR', 70)]:
        ds.execute(
            "INSERT INTO sub_domains (id, name, code, domain_id) VALUES (?, ?, ?, ?)",
            [sid, code, code, did])
    ds.execute(
        "INSERT INTO permission_set_dimension_scopes "
        "(permission_set_id, dimension_code, dimension_values, inherit_children) "
        "VALUES (?, ?, ?, ?)",
        [1803, 'version', json.dumps([2, 11, 12]), 1]
    )


def make_scope_alignment_ds() -> Iterator[object]:
    """创建临时 SQLite DB + DS wrapper，供 F1 §5.2 护栏 1「读 ⊆ 管」巡检测试。

    表: orgs(含 code/parent_id) + org_members + permission_sets +
        org_permission_sets + data_permission_rules + permission_set_dimension_scopes
    """
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_path = db_file.name
    db_file.close()
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._dimension_scope_engine_helpers')
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS orgs (
            id INTEGER PRIMARY KEY, code TEXT, name TEXT,
            parent_id INTEGER REFERENCES orgs(id), manager_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, org_id INTEGER NOT NULL,
            is_manager INTEGER DEFAULT 0, UNIQUE(user_id, org_id)
        );
        CREATE TABLE IF NOT EXISTS permission_sets (
            id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT,
            description TEXT, is_system INTEGER DEFAULT 0, priority INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS org_permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL, permission_set_id INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS data_permission_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            rule_type VARCHAR(50) NOT NULL DEFAULT 'condition',
            resource_type VARCHAR(200), condition TEXT,
            is_denied INTEGER DEFAULT 0,
            permission_level VARCHAR(50) DEFAULT 'read',
            expires_at VARCHAR(50)
        );
        CREATE TABLE IF NOT EXISTS permission_set_dimension_scopes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            dimension_code TEXT NOT NULL,
            dimension_values TEXT,
            inherit_children INTEGER DEFAULT 1,
            scope_mode VARCHAR(20) DEFAULT 'include'
        );
        -- 组织树: 1(根) → 2 → 3; 4(独立根)
        INSERT INTO orgs (id, code, name, parent_id) VALUES
            (1, 'HQ', '总部', NULL),
            (2, 'BU', '事业部', 1),
            (3, 'PUR', '采购部', 2),
            (4, 'IND', '独立部门', NULL);
    """)
    conn.commit()

    class MockDS:
        def __init__(self, connection):
            self._conn = connection

        def execute(self, sql, params=None):
            cursor = self._conn.cursor()
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            self._conn.commit()
            return cursor

        def commit(self):
            self._conn.commit()

    try:
        yield MockDS(conn)
    finally:
        conn.close()
        os.unlink(db_path)


def seed_aligned_role(ds, permission_set_id: int, bind_org_id: int,
                      user_id: int, read_values: list,
                      manage_condition: str) -> None:
    """建一个「读范围与管范围由同一角色表达」的对齐样本。

    - 读范围: permission_set_dimension_scopes(dim=org, values=read_values, inherit=1)
    - 管理范围: data_permission_rules(resource_type=org, condition=manage_condition)
    - 角色绑定到 bind_org_id；user_id 归属 bind_org_id
    """
    import json
    ds.execute(
        "INSERT OR IGNORE INTO permission_sets (id, code, name) VALUES (?, ?, ?)",
        [permission_set_id, f'PS{permission_set_id}', f'权限集{permission_set_id}'],
    )
    ds.execute(
        "INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)",
        [bind_org_id, permission_set_id],
    )
    ds.execute(
        "INSERT INTO permission_set_dimension_scopes "
        "(permission_set_id, dimension_code, dimension_values, inherit_children) "
        "VALUES (?, 'org', ?, 1)",
        [permission_set_id, json.dumps(read_values)],
    )
    ds.execute(
        "INSERT INTO data_permission_rules "
        "(permission_set_id, rule_type, resource_type, condition) "
        "VALUES (?, 'condition', 'org', ?)",
        [permission_set_id, manage_condition],
    )
    ds.execute(
        "INSERT OR IGNORE INTO org_members (user_id, org_id) VALUES (?, ?)",
        [user_id, bind_org_id],
    )


def seed_menu_domain(ds) -> None:
    """添加 menu_domain 行 (供 derive_* 测试)."""
    import json
    ds.execute(
        "INSERT INTO menus (menu_code, menu_name, primary_object_type, object_types, auto_generated, is_active, required_permissions) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ['menu_domain', 'Domain Menu', 'domain', json.dumps(['domain']), 1, 1, json.dumps(['domain:read'])]
    )
