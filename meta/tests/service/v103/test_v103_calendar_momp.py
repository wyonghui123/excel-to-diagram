# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY 等），双后端已验证。
# ALLOW_RAW_SQL: 测试在用例级最小库直写 menus/permissions DDL 与种子，验证 v103 迁移。
"""[v103] 作业日历页改版迁移测试（object_list → multi_object_hub）

覆盖 v103__calendar_momp_page.py 的三件事:
  1. calendar-list 升级为 multi_object_hub，object_types 跨承载 calendar_day
  2. calendar_day-list 存量行与 menu_permissions 冗余行被物理删除
  3. verify 会拦下「权限码不存在」——这是 v099~v102 反复踩过的坑
     （前端路由守卫按 every 判定，required_permissions 里混入假码会整页被拦）
"""
import importlib.util
import json
import os
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.tests import test_db_support as _tds  # noqa: E402

_MIGRATION = (Path(__file__).resolve().parents[3]
              / 'migrations' / 'v103__calendar_momp_page.py')

_DDL = """
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code VARCHAR(200) NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200),
    page_type VARCHAR(200) NOT NULL,
    object_types TEXT,
    primary_object_type VARCHAR(200),
    bo_bindings TEXT,
    required_permissions TEXT,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    color VARCHAR(200),
    sort_order INTEGER,
    is_active INTEGER,
    show_in_sidebar INTEGER,
    auto_generated INTEGER
);
CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT,
                          code VARCHAR(200) NOT NULL);
CREATE TABLE menu_permissions (
    menu_code VARCHAR(200) NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200) NOT NULL,
    required_permissions TEXT
);
CREATE TABLE permission_set_menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    menu_code VARCHAR(200) NOT NULL
);
"""

_REAL_CODES = [
    'calendar:calendar_create', 'calendar:calendar_read',
    'calendar:calendar_update', 'calendar:calendar_delete',
    'calendar:calendar_list',
    'calendar_day:calendar_day_create', 'calendar_day:calendar_day_read',
    'calendar_day:calendar_day_update', 'calendar_day:calendar_day_delete',
    'calendar_day:calendar_day_list',
]


def _load_module():
    spec = importlib.util.spec_from_file_location('v103_calendar_momp', _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed(tmp_path, permissions=None):
    conn = _tds.new_compat_conn('calendar_momp.db', tmp_path=tmp_path)
    conn.executescript(_DDL)
    for code in (permissions if permissions is not None else _REAL_CODES):
        conn.execute("INSERT INTO permissions (code) VALUES (?)", (code,))
    rows = [
        ('calendar-list', '作业日历管理', '/calendar', 'object_list',
         '["calendar"]', 'calendar', 0, 1,
         json.dumps(_REAL_CODES[:5]), 'master-data'),
        ('calendar_day-list', '日历例外日管理', '/calendar-day', 'object_list',
         '["calendar_day"]', 'calendar_day', 0, 1,
         json.dumps(_REAL_CODES[5:]), 'master-data'),
    ]
    for (code, name, path, ptype, ots, pot, auto, active, perms, parent) in rows:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, auto_generated, is_active, "
            "required_permissions, parent_menu, bo_bindings) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')",
            (code, name, path, ptype, ots, pot, auto, active, perms, parent),
        )
        conn.execute(
            "INSERT INTO menu_permissions (menu_code, menu_name, menu_path, "
            "required_permissions) VALUES (?, ?, ?, ?)",
            (code, name, path, perms),
        )
    conn.commit()
    return conn


def _fetch(conn, code):
    return conn.execute(
        "SELECT page_type, auto_generated, is_active, menu_path, "
        "primary_object_type, object_types, required_permissions "
        "FROM menus WHERE menu_code = ?", (code,)).fetchone()


def _count(conn, table, code):
    return conn.execute(
        f"SELECT COUNT(1) FROM {table} WHERE menu_code = ?", (code,)).fetchone()[0]


class TestUpgrade:
    def test_calendar_list_becomes_hub_with_calendar_day(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True

        row = _fetch(conn, 'calendar-list')
        assert row[0] == 'multi_object_hub'
        assert row[1] == 0
        assert row[2] == 1
        assert row[3] == '/calendar'
        assert row[4] == 'calendar'
        assert set(json.loads(row[5])) == {'calendar', 'calendar_day'}
        assert json.loads(row[6]) == _REAL_CODES

    def test_retired_menu_and_permission_rows_removed(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True

        assert _fetch(conn, 'calendar_day-list') is None
        assert _count(conn, 'menu_permissions', 'calendar_day-list') == 0
        assert _count(conn, 'menu_permissions', 'calendar-list') == 1

    def test_idempotent(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True
        first = _fetch(conn, 'calendar-list')
        assert mod.migrate_conn(conn) is True
        assert _fetch(conn, 'calendar-list') == first


class TestVerify:
    def test_verify_passes_after_migrate(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True
        assert mod.verify_conn(conn) is True

    def test_verify_fails_on_missing_permission_code(self, tmp_path):
        conn = _seed(tmp_path, permissions=_REAL_CODES[:5])
        mod = _load_module()
        assert mod.migrate_conn(conn) is True
        assert mod.verify_conn(conn) is False

    def test_verify_fails_when_retired_menu_still_present(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "auto_generated, is_active) VALUES "
            "('calendar_day-list', '日历例外日管理', '/calendar-day', "
            "'object_list', 0, 1)")
        conn.commit()
        assert mod.verify_conn(conn) is False


class TestDowngrade:
    def test_downgrade_restores_object_list(self, tmp_path):
        conn = _seed(tmp_path)
        mod = _load_module()
        assert mod.migrate_conn(conn) is True
        assert mod.downgrade_conn(conn) is True
        row = _fetch(conn, 'calendar-list')
        assert row[0] == 'object_list'
        assert json.loads(row[5]) == ['calendar']
        assert len(json.loads(row[6])) == 5
