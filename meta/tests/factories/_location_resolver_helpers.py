# -*- coding: utf-8 -*-
"""位置解析 / 作业内核来源校验测试夹具（裸 SQL 收口处）。

【为什么放在 factories/】
  `meta/tests/conftest.py::_check_raw_sql_in_tests` 会把含裸 SQL DML
  (`INSERT INTO` / `UPDATE x SET` / `DELETE FROM`) 的测试文件整体 skip。
  本模块把建表 + 种子 DML 收到 factories 白名单目录，测试文件只调用函数，
  从而默认口径即运行，无需 `ALLOW_RAW_SQL=1` 逃逸。

【对外接口】
  build_location_db()                     —— 位置/作业区/工作中心内存库
  build_profile_db(extra_profiles=None)   —— task_kind_profiles 内存库
  add_profile(conn, kind, allowed)        —— 追加一条作业类型配置
"""
import sqlite3


def build_location_db():
    """构造三类交叉场景共用的位置主数据库（内存）。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._location_resolver_helpers')
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(
        '''
        CREATE TABLE locations (
            id INTEGER PRIMARY KEY,
            code TEXT,
            parent_id INTEGER,
            location_type TEXT
        );
        CREATE TABLE work_area_locations (
            id INTEGER PRIMARY KEY,
            work_area_id INTEGER,
            location_id INTEGER
        );
        CREATE TABLE work_area_resource_groups (
            id INTEGER PRIMARY KEY,
            work_area_id INTEGER,
            resource_group_id INTEGER
        );
        ''')
    # 场景一（工厂内仓储）：site1 → wh2 → zone3 → bin4，作业区 wa10 / 工作中心 rg20
    conn.executescript(
        '''
        INSERT INTO locations VALUES
            (1, 'SITE_A', NULL, 'site'),
            (2, 'WH_A',   1,    'warehouse'),
            (3, 'ZONE_A', 2,    'zone'),
            (4, 'BIN_A',  3,    'bin');
        INSERT INTO work_area_locations VALUES (1, 10, 4);
        INSERT INTO work_area_resource_groups VALUES (1, 10, 20);
        ''')
    # 场景二（仓库内加工）：同一棵树，另一库位 bin5 属加工作业区 wa11 / rg21
    conn.executescript(
        '''
        INSERT INTO locations VALUES (5, 'BIN_B', 3, 'bin');
        INSERT INTO work_area_locations VALUES (2, 11, 5);
        INSERT INTO work_area_resource_groups VALUES (2, 11, 21);
        ''')
    # 场景三（配送交付）：site6 → wh7 → zone8（交付暂存区，无 bin）
    conn.executescript(
        '''
        INSERT INTO locations VALUES
            (6, 'SITE_C', NULL, 'site'),
            (7, 'WH_C',   6,    'warehouse'),
            (8, 'STAGE_C', 7,   'zone');
        INSERT INTO work_area_locations VALUES (3, 12, 8);
        ''')
    conn.commit()
    return conn


def build_profile_db(extra_profiles=None):
    """构造 task_kind_profiles 内存库，默认 seed 上架作业类型。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._location_resolver_helpers')
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(
        '''
        CREATE TABLE task_kind_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER DEFAULT 1,
            kind TEXT,
            is_enabled INTEGER DEFAULT 1,
            transaction_profile TEXT DEFAULT 'none',
            is_warehouse_task_required INTEGER DEFAULT 0,
            allowed_doc_ref_types TEXT
        );
        ''')
    conn.execute(
        'INSERT INTO task_kind_profiles '
        '(tenant_id, kind, is_enabled, allowed_doc_ref_types) '
        "VALUES (1, 'wms_putaway', 1, 'receipt_line,delivery')")
    for kind, allowed in (extra_profiles or []):
        add_profile(conn, kind, allowed)
    conn.commit()
    return conn


def add_profile(conn, kind, allowed, enabled=1):
    """追加一条作业类型配置（用于验证新增 kind_code 零 Python 改动）。"""
    conn.execute(
        'INSERT INTO task_kind_profiles '
        '(tenant_id, kind, is_enabled, allowed_doc_ref_types) '
        'VALUES (1, ?, ?, ?)', [kind, enabled, allowed])
    conn.commit()


def build_profile_db_file(path, wms_putaway_allowed='receipt_line',
                          base_kinds=('wms_pick', 'wms_putaway')):
    """在磁盘上构造 v425 迁移测试用的 task_kind_profiles 库。

    仅预置 v371 已覆盖的两类场景 kind，用于验证 v425 补齐其余三类 + 追加来源。
    """
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.executescript(
        '''
        CREATE TABLE task_kind_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER DEFAULT 1,
            kind TEXT,
            label TEXT,
            category TEXT,
            is_warehouse_task_required INTEGER DEFAULT 0,
            transaction_profile TEXT DEFAULT 'none',
            stock_mode TEXT DEFAULT 'any',
            allowed_doc_ref_types TEXT,
            allowed_group_types TEXT,
            result_profile TEXT DEFAULT 'none',
            phase TEXT DEFAULT 'P1',
            is_enabled INTEGER DEFAULT 1,
            created_at TEXT
        );
        ''')
    for kind in base_kinds:
        conn.execute(
            'INSERT INTO task_kind_profiles '
            '(tenant_id, kind, label, category, allowed_doc_ref_types, '
            'created_at) VALUES (?, ?, ?, ?, ?, datetime(\'now\'))',
            [1, kind, kind, 'move', wms_putaway_allowed])
    conn.commit()
    return str(path)