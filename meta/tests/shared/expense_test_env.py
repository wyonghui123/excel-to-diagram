# ALLOW_RAW_SQL: 财务费控测试夹具：在隔离临时库建最小外部表并应用 v603 迁移
# -*- coding: utf-8 -*-
"""财务费控 P0 测试环境构建器（service/API 用例共用）。

做法:
  1. 隔离临时库先建最小外部依赖表（orgs/currencies/currency_rates/employees/
     users/person_profiles/assignment/projects/project_tasks/attachments/
     attachment_links/audit_logs）与迁移前元数据旧表；
  2. 直接执行 v603 迁移，得到 8 张 expense_* 表 + 31 枚举 + 45 权限 + 4 菜单 +
     4 编号序列 + 9 文档类型 + 7 控制参数 + 6 默认类别；
  3. 返回 SQLiteAdapter（与生产同款 DataSource API）。
"""
from __future__ import annotations

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.sql_adapters import SQLiteAdapter
from meta.migrations import v603__finance_expense_control_metadata as v603
from meta.migrations import v604__finance_expense_p1_metadata as v604

OLD_AND_SUPPORT_DDL = """
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT,
    decimal_places INTEGER DEFAULT 2, tenant_id INTEGER DEFAULT 1);
CREATE TABLE currency_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, currency_id INTEGER,
    to_currency_id INTEGER, rate REAL, valid_from TEXT, rate_type TEXT,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1);
CREATE TABLE project_tasks (
    id INTEGER PRIMARY KEY, project_id INTEGER, name TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1);
CREATE TABLE attachments (
    id INTEGER PRIMARY KEY, file_name TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE attachment_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT, attachment_id INTEGER,
    target_type TEXT, target_id INTEGER, status TEXT DEFAULT 'active',
    created_at TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY, employee_no TEXT, name TEXT,
    person_profile_id INTEGER, user_id INTEGER, org_id INTEGER,
    location_id INTEGER, position TEXT, job_grade TEXT,
    employment_type TEXT, manager_employee_id INTEGER,
    hire_date TEXT, termination_date TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1);
CREATE TABLE users (
    id INTEGER PRIMARY KEY, username TEXT, party_id INTEGER,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE person_profiles (
    id INTEGER PRIMARY KEY, party_id INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE assignment (
    id INTEGER PRIMARY KEY, employment_id INTEGER, org_unit_id INTEGER,
    location_id INTEGER, assignment_type TEXT, is_primary INTEGER,
    status TEXT DEFAULT 'active', effective_start_date TEXT,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, log_category TEXT, log_level TEXT,
    object_type TEXT, object_id TEXT, action TEXT, field_name TEXT,
    old_value TEXT, new_value TEXT, user_id INTEGER, user_name TEXT,
    ip_address TEXT, user_agent TEXT, created_at TEXT, trace_id TEXT,
    transaction_id TEXT, change_set_id TEXT, reason_code TEXT,
    agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT,
    agent_reasoning TEXT, status TEXT, extra_data TEXT,
    parent_object_type TEXT, parent_object_id TEXT, outcome TEXT,
    retention_until TEXT, cascade_root_id TEXT, cascade_root_action TEXT,
    error_message TEXT, action_kind TEXT, prev_hash TEXT, row_hash TEXT,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT,
    name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER,
    is_system INTEGER, created_at TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT, menu_code TEXT UNIQUE,
    menu_name TEXT, menu_path TEXT, page_type TEXT, object_types TEXT,
    primary_object_type TEXT, required_permissions TEXT, parent_menu TEXT,
    icon TEXT, description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, menu_code TEXT UNIQUE,
    menu_name TEXT, menu_path TEXT, required_permissions TEXT,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_by TEXT, updated_by TEXT,
    code TEXT, name TEXT, domain TEXT, value_type TEXT, enum_type_id TEXT,
    target_bo TEXT, default_value TEXT, description TEXT, status TEXT,
    created_at TEXT, updated_at TEXT, tolerance_direction TEXT,
    tolerance_basis TEXT, tenant_id INTEGER, uid TEXT);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    pattern TEXT, scope_fields TEXT, date_field TEXT, start_value INTEGER,
    on_exhaust TEXT, preview TEXT, status TEXT, description TEXT,
    created_at TEXT);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
    scope_bo TEXT, level TEXT, is_default INTEGER, number_sequence_id INTEGER,
    document_category TEXT, status TEXT, sort_order INTEGER, description TEXT,
    tenant_id INTEGER, created_at TEXT);
"""


def _is_pg_backend():
    from meta.core import db_backends as _db
    return _db.resolve_test_backend() == _db.BACKEND_PG


def _pg_init_schema(adapter):
    """在已连接 schema 的适配器上建支持表 + v603/v604 建表与种子。"""
    from meta.tests.test_db_support import _AdapterCompatConnection
    conn = _AdapterCompatConnection(adapter)
    conn.executescript(OLD_AND_SUPPORT_DDL)
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (9, 'HQ', '总部')")
    conn.executemany(
        'INSERT INTO currencies (id, code, name, decimal_places) VALUES (?, ?, ?, ?)',
        [(1, 'CNY', '人民币', 2), (2, 'USD', '美元', 2)])
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
        "org_id, location_id, position, job_grade, employment_type, "
        "manager_employee_id, hire_date, status) "
        "VALUES (21, 'E0001', '张三', 11, 1, 9, 1, '工程师', 'P5', 'full_time', "
        "NULL, '2020-01-01', 'active')")
    conn.execute(
        "INSERT INTO users (id, username, party_id) VALUES (1, 'zhangsan', 101)")
    conn.execute(
        'INSERT INTO person_profiles (id, party_id) VALUES (11, 101)')
    conn.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, location_id, "
        "assignment_type, is_primary, status, effective_start_date) "
        "VALUES (31, 21, 9, 1, 'primary', 1, 'active', '2020-01-01')")
    conn.execute(
        "INSERT INTO projects (id, code, name, status) VALUES (10, 'P10', '项目A', 'active')")
    conn.execute(
        "INSERT INTO project_tasks (id, project_id, name) VALUES (101, 10, '任务A')")
    conn.execute("INSERT INTO attachments (id, file_name) VALUES (1, 'receipt.pdf')")
    conn.commit()
    assert v603.migrate_conn(conn) is True
    assert v604.migrate_conn(conn) is True
    conn.commit()


def _pg_template_schema():
    """进程内/槽位级模板 schema（建一次），用例按克隆复用（避免每例重放迁移）。"""
    import uuid
    from meta.tests import pg_test_provider as _pg
    prefix = _pg._schema_prefix()
    target = prefix + 'expense_tpl'
    if _pg._schema_exists(target) and _pg._template_has_tables(target):
        return target
    staging = prefix + 'expense_tplb_' + uuid.uuid4().hex[:8]
    _pg._create_schema(staging)
    adapter = None
    try:
        adapter, _app = _pg._connect_adapter(staging)
        _pg_init_schema(adapter)
    except Exception:
        if adapter is not None:
            try:
                adapter.disconnect()
            except Exception:  # noqa: BLE001
                pass
        _pg._safe_drop_schema(staging)
        raise
    else:
        adapter.disconnect()
    cur = _pg._admin().cursor()
    try:
        cur.execute('ALTER SCHEMA %s RENAME TO %s' % (
            _pg._quote_ident(staging), _pg._quote_ident(target)))
    except Exception:
        _pg._safe_drop_schema(staging)
        if not _pg._schema_exists(target):
            raise
    finally:
        cur.close()
    return target


def _build_env_pg():
    """PG 后端：克隆进程内模板 schema，返回兼容连接。"""
    from meta.tests import test_db_support as _tds
    from meta.tests import pg_test_provider as _pg
    template = _pg_template_schema()
    adapter, schema, _app = _pg._create_case_schema()
    try:
        _pg._clone_template_into(adapter, template, schema)
    except Exception:
        try:
            adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        _pg._safe_drop_schema(schema)
        raise
    return _tds._AdapterCompatConnection(adapter), None


def build_env(tmp_path):
    """创建临时库 + 最小外部表 + v603 迁移，返回 (adapter, db_path)。"""
    if _is_pg_backend():
        return _build_env_pg()
    db_path = str(tmp_path / 'expense_env.db')
    conn = sqlite3.connect(db_path)
    conn.executescript(OLD_AND_SUPPORT_DDL)
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (9, 'HQ', '总部')")
    conn.executemany(
        'INSERT INTO currencies (id, code, name, decimal_places) VALUES (?, ?, ?, ?)',
        [(1, 'CNY', '人民币', 2), (2, 'USD', '美元', 2)])
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
        "org_id, location_id, position, job_grade, employment_type, "
        "manager_employee_id, hire_date, status) "
        "VALUES (21, 'E0001', '张三', 11, 1, 9, 1, '工程师', 'P5', 'full_time', "
        "NULL, '2020-01-01', 'active')")
    conn.execute(
        "INSERT INTO users (id, username, party_id) VALUES (1, 'zhangsan', 101)")
    conn.execute(
        'INSERT INTO person_profiles (id, party_id) VALUES (11, 101)')
    conn.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, location_id, "
        "assignment_type, is_primary, status, effective_start_date) "
        "VALUES (31, 21, 9, 1, 'primary', 1, 'active', '2020-01-01')")
    conn.execute(
        "INSERT INTO projects (id, code, name, status) VALUES (10, 'P10', '项目A', 'active')")
    conn.execute(
        "INSERT INTO project_tasks (id, project_id, name) VALUES (101, 10, '任务A')")
    conn.execute("INSERT INTO attachments (id, file_name) VALUES (1, 'receipt.pdf')")
    conn.commit()
    conn.close()
    assert v603.migrate(db_path) is True
    assert v603.verify(db_path) is True
    assert v604.migrate(db_path) is True
    assert v604.verify(db_path) is True
    adapter = SQLiteAdapter()
    adapter.connect(path=db_path)
    adapter.execute('PRAGMA foreign_keys=OFF')
    return adapter, db_path


def seed_employee(adapter, employee_id=22, name='经理', manager_employee_id=None,
                  user_id=2, party_id=102, org_id=9, job_grade='P6'):
    adapter.execute('DELETE FROM employees WHERE id = ?', (employee_id,))
    adapter.execute('DELETE FROM users WHERE id = ?', (user_id,))
    adapter.execute('DELETE FROM person_profiles WHERE id = ?', (employee_id + 100,))
    adapter.execute('DELETE FROM assignment WHERE id = ?', (employee_id + 10,))
    adapter.execute(
        'INSERT INTO employees (id, employee_no, name, person_profile_id, '
        'user_id, org_id, location_id, position, job_grade, employment_type, '
        "manager_employee_id, hire_date, status) VALUES (?, ?, ?, ?, ?, ?, 1, '经理', "
        "?, 'full_time', ?, '2020-01-01', 'active')",
        (employee_id, 'E%04d' % employee_id, name, employee_id + 100, user_id,
         org_id, job_grade, manager_employee_id))
    adapter.execute(
        'INSERT INTO users (id, username, party_id) VALUES (?, ?, ?)',
        (user_id, 'user%d' % employee_id, party_id))
    adapter.execute(
        'INSERT INTO person_profiles (id, party_id) VALUES (?, ?)',
        (employee_id + 100, party_id))
    adapter.execute(
        'INSERT INTO assignment (id, employment_id, org_unit_id, '
        "location_id, assignment_type, is_primary, status, effective_start_date) "
        "VALUES (?, ?, ?, 1, 'primary', 1, 'active', '2020-01-01')",
        (employee_id + 10, employee_id, org_id))
    adapter.commit()


def set_manager(adapter, employee_id=21, manager_employee_id=22):
    adapter.execute('UPDATE employees SET manager_employee_id = ? WHERE id = ?',
                    (manager_employee_id, employee_id))
    adapter.commit()


def category(ds, code):
    from meta.services.expense_common import fetch_one
    row = fetch_one(ds, 'SELECT * FROM expense_categories WHERE code = ?', (code,),
                    'expense_categories')
    assert row, '默认费用类别缺失: %s' % code
    return row
