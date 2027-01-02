# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：工程变更单测试依赖临时 SQLite + v200 迁移，PG 下模块级 skip
# ALLOW_RAW_SQL: 批228 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""G4 工程 BOM 消费方：工程变更单（ECM）验收测试

覆盖 AC-G4-1 ~ AC-G4-11:
  1  工程 BOM 不参与生产展开
  2  diff 精确产出 add / modify / remove + ambiguous（不落表）
  3  add / modify / remove 应用到生产 BOM
  4  apply 显式事务失败回滚
  5  通用 BO 路径改 status 被拒（skip_generic_api / requires_state_machine）
  6  apply 时结构 revision 漂移拒绝
  7  同一目标结构已有 approved 变更时 apply 拒绝
  8  所有动作写审计（人 / 时间 / 前后状态）
  9  where-used 只读（受影响父项结构 + 在途工单）
 10  apply 幂等（重复调用不重复写）
 11  apply 不改 item_structures.revision；工程 / 生产展开按生效日切换

建库一律临时文件 SQLite + 真实 v200 迁移（不连生产库）。
运行: python D:\\filework\\test.py --file meta/tests/test_engineering_change.py
"""
import json
import os
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, timedelta

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from meta.tests import test_db_support as _b227_tds
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

import meta.api.engineering_change_api as ec_api  # noqa: E402
import meta.services.auth_middleware as auth_mw  # noqa: E402
from meta.core.task_state_machine import (  # noqa: E402
    TaskTransitionError,
    check_meta_object_status_update,
)
from meta.migrations import v200__engineering_change as v200  # noqa: E402
from meta.migrations import v461__engineering_change_v16_fields as v461  # noqa: E402
from meta.migrations import v462__engineering_change_baseline as v462  # noqa: E402
from meta.migrations import v463__engineering_change_auto_apply as v463  # noqa: E402
from meta.services.engineering_change_service import (  # noqa: E402
    IMPACT_ACTIVE_DEFINITION_STATUS,
    IMPACT_EXCLUDED_ORDER_STATUSES,
    IMPACT_OPEN_LINE_STATUS,
    IMPACT_SOURCES,
    STATUSES,
    EngineeringChangeError,
    EngineeringChangeService,
)
from meta.services.item_structure_explode_service import (  # noqa: E402
    ItemStructureExplodeService,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 工程变更单测试依赖临时 SQLite + v200 迁移，PG 下模块级 skip'),
]

EFF = (date.today() + timedelta(days=5)).isoformat()
EFF_PREV = (date.today() + timedelta(days=4)).isoformat()

_SCHEMA = """
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    project_no TEXT,
    name TEXT
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    item_type TEXT,
    status TEXT
);
CREATE TABLE item_structures (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL,
    usage TEXT NOT NULL DEFAULT 'production',
    alternative_no INTEGER NOT NULL DEFAULT 1,
    revision TEXT NOT NULL,
    base_qty REAL NOT NULL DEFAULT 1,
    base_uom_id INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    created_at DATETIME,
    created_by TEXT,
    updated_at DATETIME,
    updated_by TEXT
);
CREATE TABLE item_structure_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    structure_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    component_item_id INTEGER NOT NULL,
    qty_per REAL,
    fixed_qty REAL,
    scrap_rate REAL NOT NULL DEFAULT 0,
    optional_flag INTEGER NOT NULL DEFAULT 0,
    default_flag INTEGER NOT NULL DEFAULT 0,
    default_qty REAL,
    min_qty REAL,
    max_qty REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    operation_seq INTEGER,
    phantom_flag INTEGER NOT NULL DEFAULT 0,
    substitute_group_code TEXT,
    included_in_base_price INTEGER NOT NULL DEFAULT 0,
    bom_price REAL,
    note TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_at DATETIME,
    updated_by TEXT
);
CREATE UNIQUE INDEX uidx_item_structure_line_no
    ON item_structure_lines (structure_id, line_no);
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY,
    work_order_no TEXT,
    status TEXT,
    created_at DATETIME
);
CREATE TABLE work_order_components (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER NOT NULL,
    structure_line_id INTEGER,
    component_item_id INTEGER NOT NULL,
    line_no INTEGER,
    qty_per REAL,
    qty_required REAL
);
CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type TEXT NOT NULL,
    object_id INTEGER,
    event_type TEXT,
    changed_fields TEXT,
    old_values TEXT,
    new_values TEXT,
    payload TEXT,
    channels TEXT,
    status TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at DATETIME,
    delivered_at TEXT,
    audit_log_id INTEGER,
    retention_until TEXT
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    status TEXT
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    line_no TEXT,
    item_id INTEGER,
    qty REAL,
    requested_date DATE,
    status TEXT
);
CREATE TABLE work_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    status TEXT
);
CREATE TABLE work_definition_item_requirements (
    id INTEGER PRIMARY KEY,
    definition_id INTEGER NOT NULL,
    operation_seq INTEGER,
    item_id INTEGER,
    qty_per REAL
);
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY,
    org_id INTEGER,
    location_id INTEGER,
    item_id INTEGER,
    stock_status TEXT,
    qty_on_hand REAL,
    qty_reserved REAL
);
"""


class _DS:
    """最小数据源：query / execute / transaction（供服务直连 sqlite）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])

    def insert(self, table, data):
        """ChangeNotificationService.publish_event 的最小写入口。"""
        cols = list(data.keys())
        cursor = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join(['?'] * len(cols))),
            [data[c] for c in cols]
        )
        return cursor.lastrowid

    @contextmanager
    def transaction(self):
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


def _seed(conn):
    conn.executescript("""
        INSERT INTO projects (id, project_no, name) VALUES (10, 'P-10', '项目十');
        INSERT INTO items (id, code, name, item_type, status) VALUES
            (100, 'I-100', '整机', 'goods', 'active'),
            (200, 'I-200', '组件A', 'goods', 'active'),
            (201, 'I-201', '组件B', 'goods', 'active'),
            (202, 'I-202', '组件C', 'goods', 'active'),
            (203, 'I-203', '组件D', 'goods', 'active'),
            (300, 'I-300', '其它整机', 'goods', 'active');

        INSERT INTO item_structures
            (id, item_id, usage, alternative_no, revision, base_qty, base_uom_id,
             status, valid_from)
        VALUES
            (10, 100, 'engineering', 1, 'ENG-1', 1, 1, 'active', '2020-01-01'),
            (20, 100, 'production',  1, 'PROD-1', 1, 1, 'active', '2020-01-01'),
            (30, 300, 'production',  1, 'PROD-2', 1, 1, 'active', '2020-01-01'),
            (40, 300, 'engineering', 1, 'ENG-2', 1, 1, 'active', '2020-01-01');

        INSERT INTO item_structure_lines
            (id, structure_id, line_no, component_item_id, qty_per, operation_seq,
             valid_from)
        VALUES
            (1, 10, 1, 200, 2, 10, '2020-01-01'),
            (2, 10, 2, 201, 3, 20, '2020-01-01'),
            (3, 10, 3, 203, 1, 30, '2020-01-01'),
            (11, 20, 11, 200, 2, 10, '2020-01-01'),
            (12, 20, 12, 201, 1, 20, '2020-01-01'),
            (13, 20, 13, 202, 1, 40, '2020-01-01'),
            (21, 30, 21, 201, 4, 10, '2020-01-01'),
            (22, 40, 1, 200, 5, 10, '2020-01-01');

        INSERT INTO work_orders (id, work_order_no, status, created_at)
        VALUES (1000, 'WO-OPEN', 'In Progress', '2026-01-01'),
               (1001, 'WO-CLOSED', 'Closed', '2026-01-01');
        INSERT INTO work_order_components
            (id, work_order_id, structure_line_id, component_item_id, line_no,
             qty_per, qty_required)
        VALUES (1, 1000, 12, 201, 12, 1, 5),
               (2, 1001, 21, 200, 21, 4, 32);

        -- P2-2 影响预览：采购 / 备件需求 / 库存余额
        INSERT INTO purchase_orders (id, order_no, status) VALUES
            (900, 'PO-OPEN', 'confirmed'),
            (901, 'PO-CLOSED', 'closed'),
            (902, 'PO-CANCELLED', 'cancelled');
        INSERT INTO purchase_order_lines
            (id, order_id, line_no, item_id, qty, requested_date, status)
        VALUES
            (910, 900, '1', 201, 6, '2026-12-20', 'open'),
            (911, 900, '2', 201, 2, '2026-12-21', 'closed'),
            (912, 901, '1', 202, 3, '2026-12-22', 'open'),
            (913, 902, '1', 203, 1, '2026-12-23', 'open');
        INSERT INTO work_definitions (id, code, status) VALUES
            (920, 'WD-ACTIVE', 'active'),
            (921, 'WD-OBSOLETE', 'obsolete');
        INSERT INTO work_definition_item_requirements
            (id, definition_id, operation_seq, item_id, qty_per) VALUES
            (930, 920, 10, 201, 1),
            (931, 921, 10, 201, 2),
            (932, 920, 20, 203, 0.5);
        INSERT INTO inventory_balances
            (id, org_id, location_id, item_id, stock_status,
             qty_on_hand, qty_reserved) VALUES
            (940, 1, 1, 201, 'available', 10, 2),
            (941, 1, 2, 201, 'available', 5, 0),
            (942, 1, 1, 202, 'available', 0, 0),
            (943, 1, 1, 203, 'available', 0, 4);
    """)


def _build_db(tmp_path):
    path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_SCHEMA)
    _seed(conn)
    conn.commit()
    conn.close()
    assert v200.migrate(path), 'v200 迁移失败'
    assert v461.migrate(path), 'v461 迁移失败'
    assert v462.migrate(path), 'v462 迁移失败'
    assert v463.migrate(path), 'v463 迁移失败'
    return path, sqlite3.connect(str(path))


@pytest.fixture(scope='module')
def _db_template(tmp_path_factory):
    """建库模板（schema + seed + v200/v461/v462/v463 迁移）模块内只跑一次。

    [TEST-EFF 2026-12-11] 原先每个用例重建一次（约 0.6-0.9s/例 × 40+ 例），
    改为模板 + 文件拷贝，用例间仍是独立库文件，隔离语义不变。
    """
    path, conn = _build_db(tmp_path_factory.mktemp('ecm_tpl'))
    conn.close()
    return path


@pytest.fixture()
def db(tmp_path, _db_template):
    path = tmp_path / 'meta.db'
    shutil.copyfile(str(_db_template), str(path))
    conn = sqlite3.connect(str(path))
    yield conn, path
    conn.close()


@pytest.fixture()
def service(db):
    conn, _path = db
    return EngineeringChangeService(_DS(conn))


def _rows(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    columns = [d[0] for d in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _diff_lines(diff):
    keys = ('line_type', 'target_structure_id', 'source_structure_id',
            'source_structure_line_id', 'structure_line_id',
            'component_item_id', 'match_key', 'operation_seq',
            'substitute_group_code', 'old_qty_per', 'new_qty_per',
            'old_fixed_qty', 'new_fixed_qty', 'old_optional_flag',
            'new_optional_flag', 'old_valid_to', 'new_valid_to')
    return [{k: row.get(k) for k in keys} for row in diff['rows']]


def _create(service, diff, **overrides):
    payload = dict(
        change_type='revise', title='G4 工程变更', reason='对账差异',
        effective_date=EFF, project_id=10,
        lines=_diff_lines(diff), actor='tester')
    payload.update(overrides)
    return service.create_change(**payload)


def _line_by_component(conn, structure_id, component_id):
    rows = _rows(conn,
                 'SELECT * FROM item_structure_lines '
                 'WHERE structure_id = ? AND component_item_id = ? '
                 'ORDER BY id', (structure_id, component_id))
    return rows[-1] if rows else None


# ======================================================================
# 迁移：幂等 / verify / rollback
# ======================================================================
_ADMIN_SCHEMA = """
CREATE TABLE projects (id INTEGER PRIMARY KEY, project_no TEXT, name TEXT);
CREATE TABLE items (id INTEGER PRIMARY KEY, item_no TEXT, name TEXT,
                    item_type TEXT, status TEXT);
CREATE TABLE enum_types (
    id VARCHAR(200) PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
    mutability TEXT NOT NULL, dimension_schema TEXT, description TEXT,
    created_at DATETIME
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT NOT NULL,
    code TEXT NOT NULL, name TEXT NOT NULL, name_en TEXT, sort_order INTEGER,
    is_active INTEGER, is_system INTEGER, created_at DATETIME
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL, resource_type TEXT, action TEXT, description TEXT,
    resource_id INTEGER, scope TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
    name TEXT, is_active INTEGER DEFAULT 1
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL, granted INTEGER DEFAULT 1,
    created_at DATETIME
);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT, menu_code TEXT UNIQUE NOT NULL,
    menu_name TEXT NOT NULL, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, bo_bindings TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    data_permission_hint TEXT, page_config TEXT, parent_menu TEXT, icon TEXT,
    color TEXT, description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER
);
CREATE TABLE menu_permissions (
    menu_code TEXT UNIQUE NOT NULL, menu_name TEXT NOT NULL, menu_path TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER,
    data_permission_hint TEXT, created_at DATETIME, updated_at DATETIME
);
"""


class TestMigration:

    def test_enum_permission_menu_seeds(self, tmp_path):
        path = tmp_path / 'admin.db'
        conn = sqlite3.connect(str(path))
        conn.executescript(_ADMIN_SCHEMA)
        conn.executescript("""
            INSERT INTO permission_sets (id, code, name, is_active)
            VALUES (1, 'admin', '管理员', 1), (2, 'default', '默认', 1);
            INSERT INTO menus (menu_code, menu_name, menu_path, page_type,
                               is_active, show_in_sidebar, auto_generated)
            VALUES ('master-data', '主数据', '/master-data', 'object_list', 1, 1, 0);
        """)
        conn.commit()
        conn.close()

        assert v200.migrate(path) is True
        assert v200.verify(path) is True

        conn = sqlite3.connect(str(path))
        rows = conn.execute(
            "SELECT code FROM permissions WHERE resource_type = "
            "'engineering_change' ORDER BY code").fetchall()
        assert [r[0] for r in rows] == [
            'engineering_change:engineering_change_apply',
            'engineering_change:engineering_change_approve',
            'engineering_change:engineering_change_create',
            'engineering_change:engineering_change_view']
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id = "
            "'engineering_change_status'").fetchone()[0] == 6
        menu = conn.execute(
            "SELECT parent_menu, sort_order FROM menus WHERE menu_code = "
            "'engineering-change'").fetchone()
        assert menu == ('master-data', 105)
        assert conn.execute(
            "SELECT COUNT(*) FROM menu_permissions WHERE menu_code = "
            "'engineering-change'").fetchone()[0] == 1
        conn.close()

    def test_migrate_verify_idempotent_rollback(self, tmp_path):
        path = tmp_path / 'bare.db'
        conn = sqlite3.connect(str(path))
        conn.executescript(_SCHEMA)
        conn.commit()
        conn.close()

        assert v200.migrate(path) is True
        assert v200.migrate(path) is True  # 幂等
        assert v200.verify(path) is True

        assert v200.rollback(path) is True
        conn = sqlite3.connect(str(path))
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='engineering_changes'").fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='engineering_change_lines'").fetchone() is None
        conn.close()


# ======================================================================
# AC-G4-2 diff
# ======================================================================
class TestDiff:

    def test_diff_add_modify_remove(self, service, db):
        conn, _path = db
        result = service.diff_structures(10, 20)
        rows = {row['component_item_id']: row for row in result['rows']}

        assert result['ambiguous'] == []
        assert result['summary'] == {'add': 1, 'modify': 1, 'remove': 1}
        assert 200 not in rows  # 未变化不产出

        modify = rows[201]
        assert modify['line_type'] == 'modify'
        assert modify['source_structure_line_id'] == 2
        assert modify['structure_line_id'] == 12
        assert modify['old_qty_per'] == 1
        assert modify['new_qty_per'] == 3
        assert modify['match_key'] == '201||20'

        add = rows[203]
        assert add['line_type'] == 'add'
        assert add['structure_line_id'] is None
        assert add['source_structure_line_id'] == 3

        remove = rows[202]
        assert remove['line_type'] == 'remove'
        assert remove['source_structure_line_id'] is None
        assert remove['structure_line_id'] == 13

        # 只读：diff 不落表
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM engineering_changes')[0]['n'] == 0
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM engineering_change_lines'
                          )[0]['n'] == 0

    def test_diff_ambiguous_when_same_key_multi_rows(self, service, db):
        conn, _path = db
        conn.execute(
            'INSERT INTO item_structure_lines '
            '(structure_id, line_no, component_item_id, qty_per, operation_seq, '
            'valid_from) VALUES (10, 99, 201, 9, 20, ?)', ('2020-01-01',))
        conn.commit()

        result = service.diff_structures(10, 20)
        keys = [row['match_key'] for row in result['ambiguous']]
        assert '201||20' in keys
        assert all(row['component_item_id'] != 201 for row in result['rows'])
        # 其它键仍正常产出
        assert {r['line_type'] for r in result['rows']} == {'add', 'remove'}

    def test_list_returns_item_and_project_names(self, service, db):
        change = _create(service, service.diff_structures(10, 20))
        result = service.list_changes(status='draft')

        assert result['total'] == 1
        row = result['items'][0]
        assert row['id'] == change['id']
        assert row['item_no'] == 'I-100'
        assert row['item_name'] == '整机'
        assert row['project_no'] == 'P-10'
        assert row['project_name'] == '项目十'
        assert row['line_count'] == 3

    def test_list_without_project_keeps_names_null(self, service, db):
        change = _create(service, service.diff_structures(10, 20), project_id=None)

        row = next(r for r in service.list_changes()['items']
                   if r['id'] == change['id'])
        assert row['project_id'] is None
        assert row['project_no'] is None
        assert row['project_name'] is None


# ======================================================================
# 多层对账 mode=multi（FR-D2-02 / IF-002）
# ======================================================================
class TestDiffMulti:

    def test_multi_mode_default_shape_and_fields(self, service, db):
        result = service.diff_structures(10, 20, mode='multi')
        assert result['mode'] == 'multi'
        assert result['source_structure_id'] == 10
        assert result['target_structure_id'] == 20
        assert result['truncated'] is False
        assert result['limit_hit'] is False
        assert result['warnings'] == []
        assert result['summary'] == {'add': 1, 'modify': 1, 'remove': 1,
                                     'moved': 0, 'ambiguous': 0}
        rows = {r['component_item_id']: r for r in result['rows']}
        assert set(rows) == {201, 202, 203}
        modify = rows[201]
        assert modify['path'] == '201[1]'
        assert modify['depth'] == 1
        assert modify['change_kind'] == 'modified'
        assert 'qty_per' in modify['changed_fields']
        assert 'component_revision' in modify['not_applicable_fields']
        assert rows[203]['line_type'] == 'add'
        assert rows[203]['change_kind'] == 'added'
        assert rows[202]['line_type'] == 'remove'
        assert rows[202]['change_kind'] == 'removed'

    def test_invalid_mode_rejected(self, service):
        with pytest.raises(EngineeringChangeError) as exc:
            service.diff_structures(10, 20, mode='deep')
        assert exc.value.rule == 'EC_DIFF_MODE_INVALID'

    def test_multi_limit_truncates(self, service):
        result = service.diff_structures(10, 20, mode='multi', limit=2)
        assert result['truncated'] is True
        assert result['limit_hit'] is True
        assert len(result['rows']) == 1

    def test_multi_recurses_child_structures(self, service, db):
        conn, _path = db
        # 组件 200 两侧各有生效子结构：工程侧子行用量 2，生产侧 5
        conn.execute(
            "INSERT INTO item_structures (id, item_id, usage, alternative_no, "
            "revision, base_qty, base_uom_id, status, valid_from) VALUES "
            "(50, 200, 'engineering', 1, 'E-200', 1, 1, 'active', '2020-01-01'), "
            "(60, 200, 'production', 1, 'P-200', 1, 1, 'active', '2020-01-01')")
        conn.execute(
            "INSERT INTO item_structure_lines (id, structure_id, line_no, "
            "component_item_id, qty_per, operation_seq, valid_from) VALUES "
            "(50, 50, 1, 202, 2, 10, '2020-01-01'), "
            "(60, 60, 1, 202, 5, 10, '2020-01-01')")
        conn.commit()
        result = service.diff_structures(10, 20, mode='multi')
        deep = [r for r in result['rows'] if r['depth'] == 2]
        assert len(deep) == 1
        row = deep[0]
        assert row['path'] == '200[0]/202[0]'
        assert row['line_type'] == 'modify'
        assert row['changed_fields'] == ['qty_per']
        assert (row['old_qty_per'], row['new_qty_per']) == (5, 2)

    def test_multi_moved_row(self, service, db):
        conn, _path = db
        conn.execute(
            "INSERT INTO item_structures (id, item_id, usage, alternative_no, "
            "revision, base_qty, base_uom_id, status, valid_from) VALUES "
            "(70, 300, 'engineering', 1, 'E-300', 1, 1, 'active', '2020-01-01'), "
            "(80, 300, 'production', 1, 'P-300', 1, 1, 'active', '2020-01-01')")
        # 工程侧顺序 [201, 203]，生产侧顺序 [203, 201] → 路径错位按 key 配对 moved
        conn.execute(
            "INSERT INTO item_structure_lines (id, structure_id, line_no, "
            "component_item_id, qty_per, operation_seq, valid_from) VALUES "
            "(70, 70, 1, 201, 1, 10, '2020-01-01'), "
            "(71, 70, 2, 203, 1, 20, '2020-01-01'), "
            "(80, 80, 1, 203, 1, 20, '2020-01-01'), "
            "(81, 80, 2, 201, 1, 10, '2020-01-01')")
        conn.commit()
        result = service.diff_structures(70, 80, mode='multi')
        assert result['summary']['moved'] == 2
        assert all(r['change_kind'] == 'moved' for r in result['rows'])


# ======================================================================
# AC-G4-3 / 4 / 6 / 7 / 8 / 10 / 11 apply 全链路
# ======================================================================
class TestApply:

    def test_create_requires_single_target_structure(self, service, db):
        conn, _path = db
        diff = service.diff_structures(10, 20)
        lines = _diff_lines(diff)
        # 明细 0 = add(203)：目标切到结构 30，来源切到结构 40（同物料 300）以隔离 P1 校验
        lines[0].update({'target_structure_id': 30, 'source_structure_id': 40,
                         'source_structure_line_id': 22})
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(change_type='revise', title='跨结构',
                                  reason='x', effective_date=EFF,
                                  lines=lines, actor='tester')
        assert exc.value.rule == 'EC_TARGET_STRUCTURE_MISMATCH'

        # 来源结构与目标结构物料不一致
        lines = _diff_lines(diff)
        lines[0].update({'source_structure_id': 40,
                         'source_structure_line_id': 22})
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(change_type='revise', title='物料不一致',
                                  reason='x', effective_date=EFF,
                                  lines=lines, actor='tester')
        assert exc.value.rule == 'EC_STRUCTURE_ITEM_MISMATCH'

    def test_revision_drift_rejected_on_apply(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')

        conn.execute("UPDATE item_structures SET revision = 'PROD-1X' WHERE id = 20")
        conn.commit()
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='applier')
        assert exc.value.rule == 'EC_REVISION_DRIFT'
        # 失败不写任何结构行 / 不迁移状态
        assert _rows(conn, 'SELECT status FROM engineering_changes WHERE id = ?',
                     (change['id'],))[0]['status'] == 'approved'
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM item_structure_lines '
                          'WHERE structure_id = 20')[0]['n'] == 3

    def test_competing_approved_change_rejected(self, service, db):
        conn, _path = db
        diff = service.diff_structures(10, 20)
        first = _create(service, diff)
        service.submit(first['id'], actor='tester')
        service.approve(first['id'], actor='manager')

        second = _create(service, diff)
        service.submit(second['id'], actor='tester')
        service.approve(second['id'], actor='manager')

        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(first['id'], actor='applier')
        assert exc.value.rule == 'EC_CONFLICT_APPROVED'

        service.cancel(second['id'], actor='manager', reason='让位')
        applied = service.apply(first['id'], actor='applier')
        assert applied['status'] == 'applied'

    def test_apply_add_modify_remove_and_idempotent(self, service, db):
        conn, _path = db
        # 结构 revision 快照（AC-G4-11）
        before_struct = _rows(conn, 'SELECT id, revision FROM item_structures '
                                    'WHERE id IN (10, 20) ORDER BY id')
        before_wo = _rows(conn, 'SELECT id, status, work_order_no FROM work_orders '
                                'ORDER BY id')
        before_woc = _rows(conn, 'SELECT * FROM work_order_components ORDER BY id')

        diff = service.diff_structures(10, 20)
        change = _create(service, diff)
        assert change['status'] == 'draft'
        assert change['change_no'].startswith('EC-')
        assert len(change['lines']) == 3

        submitted = service.submit(change['id'], actor='tester')
        assert submitted['submitted_at']
        approved = service.approve(change['id'], actor='manager', comment='OK')
        assert approved['approved_at']
        assert approved['approved_by'] == 'manager'
        result = service.apply(change['id'], actor='applier')
        assert result['status'] == 'applied'
        assert result['applied_lines'] == 3
        assert result['already_applied'] is False

        # modify：关旧（生效日前一天）+ 从来源工程行复制插新（生效日）
        old_modify = _rows(conn, 'SELECT * FROM item_structure_lines WHERE id = 12')[0]
        assert old_modify['valid_to'] == EFF_PREV
        new_modify = _line_by_component(conn, 20, 201)
        assert new_modify['valid_from'] == EFF
        assert new_modify['qty_per'] == 3
        assert new_modify['line_no'] > 13  # (structure_id, line_no) 唯一，新行另取行号

        # remove：只关旧，不删除历史
        old_remove = _rows(conn, 'SELECT * FROM item_structure_lines WHERE id = 13')[0]
        assert old_remove['valid_to'] == EFF_PREV

        # add：复制来源工程行，valid_from = 生效日
        added = _line_by_component(conn, 20, 203)
        assert added['valid_from'] == EFF
        assert added['qty_per'] == 1
        assert added['line_no'] > 13

        # AC-G4-11：不改 revision / 不新建结构版本
        after_struct = _rows(conn, 'SELECT id, revision FROM item_structures '
                                   'WHERE id IN (10, 20) ORDER BY id')
        assert before_struct == after_struct
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM item_structures')[0]['n'] == 4

        # AC-G4-3：工程 / 生产展开按生效日切换
        explode = ItemStructureExplodeService(_DS(conn))
        before = explode.explode_structure(20, as_of=EFF_PREV)
        after = explode.explode_structure(20, as_of=EFF)
        before_rows = {r['component_item_id']: r for r in before['lines']}
        after_rows = {r['component_item_id']: r for r in after['lines']}
        assert before_rows[201]['total_qty'] == 1
        assert before_rows[202]['total_qty'] == 1
        assert 203 not in before_rows
        assert after_rows[201]['total_qty'] == 3
        assert 202 not in after_rows
        assert after_rows[203]['total_qty'] == 1

        # AC-G4-10：幂等
        count_before = _rows(conn, 'SELECT COUNT(*) AS n FROM item_structure_lines '
                                   'WHERE structure_id = 20')[0]['n']
        audit_before = _rows(conn, 'SELECT COUNT(*) AS n FROM change_events '
                                   'WHERE object_type = ?', ('engineering_change',)
                             )[0]['n']
        again = service.apply(change['id'], actor='applier')
        assert again['already_applied'] is True
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM item_structure_lines '
                          'WHERE structure_id = 20')[0]['n'] == count_before
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM change_events '
                          'WHERE object_type = ?', ('engineering_change',)
                    )[0]['n'] == audit_before
        # applied 后不能重新提交
        with pytest.raises(EngineeringChangeError) as exc:
            service.submit(change['id'], actor='tester')
        assert exc.value.rule == 'EC_STATE_INVALID'

        # AC-G4-3：工单侧完全不动
        assert _rows(conn, 'SELECT id, status, work_order_no FROM work_orders '
                          'ORDER BY id') == before_wo
        assert _rows(conn, 'SELECT * FROM work_order_components ORDER BY id'
                    ) == before_woc

        # AC-G4-8：审计（人 / 时间 / 前后状态）
        events = _rows(conn, 'SELECT * FROM change_events WHERE object_type = ? '
                             'ORDER BY id', ('engineering_change',))
        actions = [json.loads(e['payload'])['action'] for e in events]
        assert actions == ['create', 'submit', 'approve', 'apply']
        payloads = [json.loads(e['payload']) for e in events]
        assert all(p['actor'] in ('tester', 'manager', 'applier') for p in payloads)
        assert (payloads[0]['old_status'], payloads[0]['new_status']) == (None, 'draft')
        assert (payloads[-1]['old_status'], payloads[-1]['new_status']) == (
            'approved', 'applied')
        assert all(e['created_at'] for e in events)

    def test_apply_uses_frozen_new_values_after_source_changed(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')

        # 批准后来源工程行被改：component 201 的 qty_per 3 → 99
        conn.execute('UPDATE item_structure_lines SET qty_per = 99 WHERE id = 2')
        conn.commit()

        service.apply(change['id'], actor='applier')
        new_modify = _line_by_component(conn, 20, 201)
        assert new_modify['qty_per'] == 3  # 固化值，而非来源行现值 99
        assert new_modify['valid_from'] == EFF

    def test_apply_transaction_rolls_back_midway(self, service, db, monkeypatch):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')

        original = service._insert_new_line
        calls = {'n': 0}

        def boom(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 2:
                raise RuntimeError('injected failure')
            return original(*args, **kwargs)

        monkeypatch.setattr(service, '_insert_new_line', boom)
        with pytest.raises(RuntimeError):
            service.apply(change['id'], actor='applier')

        # 第一笔（add）插入必须回滚；旧行未被关闭；头仍 approved
        assert _rows(conn, 'SELECT status FROM engineering_changes WHERE id = ?',
                     (change['id'],))[0]['status'] == 'approved'
        assert _rows(conn, 'SELECT COUNT(*) AS n FROM item_structure_lines '
                          'WHERE structure_id = 20')[0]['n'] == 3
        assert _rows(conn, 'SELECT valid_to FROM item_structure_lines WHERE id = 12'
                     )[0]['valid_to'] is None


# ======================================================================
# AC-G4-1 / 5 框架边界
# ======================================================================
class TestFrameworkGuards:

    def test_engineering_usage_not_exploded(self, db):
        conn, _path = db
        result = ItemStructureExplodeService(_DS(conn)).explode_item(
            100, usage='engineering', as_of=EFF)
        assert result['structure_id'] is None
        assert result['lines'] == []
        assert result['warnings'][0]['rule'] == 'item_structure_usage_not_enabled'

    def test_yaml_declares_generic_bypass_and_state_machine(self):
        schemas = os.path.join(ROOT, 'meta', 'schemas')
        header = yaml.safe_load(open(os.path.join(schemas,
                                                  'engineering_change.yaml'),
                                     encoding='utf-8'))
        line = yaml.safe_load(open(os.path.join(schemas,
                                                'engineering_change_line.yaml'),
                                   encoding='utf-8'))
        assert header['skip_generic_api'] is True
        assert header['requires_state_machine'] is True
        assert line['skip_generic_api'] is True

        # 真实 loader 注册（aspects / shared 解析）不能报错，且开关落到 MetaObject
        from meta.core.yaml_loader import (
            load_yaml_file, parse_aspects_yaml, parse_shared_properties)
        shared = parse_shared_properties(schemas)
        aspects = parse_aspects_yaml(schemas)
        header_obj = load_yaml_file(
            os.path.join(schemas, 'engineering_change.yaml'), shared, aspects)
        line_obj = load_yaml_file(
            os.path.join(schemas, 'engineering_change_line.yaml'), shared, aspects)
        assert header_obj is not None and header_obj.id == 'engineering_change'
        assert header_obj.skip_generic_api is True
        assert line_obj is not None and line_obj.id == 'engineering_change_line'
        assert line_obj.skip_generic_api is True

        assert {r['id'] for r in header['rules']} == {
            'submit_engineering_change', 'approve_engineering_change',
            'reject_engineering_change', 'cancel_engineering_change',
            'apply_engineering_change'}

        # 通用更新路径：draft → approved 不在本对象允许的迁移中，必须被拒
        assert header_obj.requires_state_machine() is True
        with pytest.raises(TaskTransitionError):
            check_meta_object_status_update(
                header_obj, {'status': 'draft'}, {'status': 'approved'})


# ======================================================================
# AC-G4-9 where-used 只读
# ======================================================================
class TestWhereUsed:

    def _snapshot(self, conn):
        tables = ('engineering_changes', 'engineering_change_lines',
                  'item_structures', 'item_structure_lines', 'work_orders',
                  'work_order_components', 'change_events',
                  'purchase_orders', 'purchase_order_lines',
                  'work_definitions', 'work_definition_item_requirements',
                  'inventory_balances')
        return {t: _rows(conn, 'SELECT * FROM %s ORDER BY id' % t)
                for t in tables}

    def test_where_used_structures_work_orders_and_read_only(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        before = self._snapshot(conn)

        result = service.where_used(change['id'])

        assert result['read_only'] is True
        # 只有发生变更的组件才算受影响（未变化的组件 200 不在变更明细中）
        assert result['affected_component_item_ids'] == [201, 202, 203]
        parent_ids = [row['structure_id'] for row in result['parent_structures']]
        assert parent_ids == [30]  # 目标 20 / 来源 10 自身不计为受影响父项
        assert [w['work_order_no'] for w in result['work_orders']] == ['WO-OPEN']
        assert result['work_orders'][0]['components'][0]['component_item_id'] == 201

        after = self._snapshot(conn)
        assert before == after  # 不得写任何表

    def test_where_used_depth_two_returns_multilevel(self, service, db):
        conn, _path = db
        # 组件 203 → structure 30（item 300）→ structure 50（item 500 使用组件 300）
        conn.execute(
            'INSERT INTO item_structures (id, item_id, usage, alternative_no, '
            'revision, base_qty, base_uom_id, status, valid_from) '
            "VALUES (50, 500, 'production', 1, 'PROD-5', 1, 1, 'active', "
            "'2020-01-01')")
        conn.execute(
            'INSERT INTO item_structure_lines '
            '(id, structure_id, line_no, component_item_id, qty_per, '
            'operation_seq, valid_from) '
            "VALUES (51, 50, 1, 300, 1, 10, '2020-01-01')")
        conn.commit()
        change = _create(service, service.diff_structures(10, 20))

        result = service.where_used(change['id'], depth=2)

        pairs = sorted((row['structure_id'], row['depth'])
                       for row in result['parent_structures'])
        assert pairs == [(30, 1), (50, 2)]
        assert result['depth'] == 2
        assert result['truncated'] is False
        # depth 上限 clamp 到 5
        assert service.where_used(change['id'], depth=99)['depth'] == 5

    def test_where_used_cycle_terminates(self, service, db):
        conn, _path = db
        # 环：组件 201 被 structure 30（item 300）使用，
        #     组件 300 又被 structure 60（item 201）使用。
        conn.execute(
            'INSERT INTO item_structures (id, item_id, usage, alternative_no, '
            'revision, base_qty, base_uom_id, status, valid_from) '
            "VALUES (60, 201, 'production', 1, 'PROD-6', 1, 1, 'active', "
            "'2020-01-01')")
        conn.execute(
            'INSERT INTO item_structure_lines '
            '(id, structure_id, line_no, component_item_id, qty_per, '
            'operation_seq, valid_from) '
            "VALUES (61, 60, 1, 300, 1, 10, '2020-01-01')")
        conn.commit()
        change = _create(service, service.diff_structures(10, 20))

        result = service.where_used(change['id'], depth=5)

        pairs = sorted((row['structure_id'], row['depth'])
                       for row in result['parent_structures'])
        assert pairs == [(30, 1), (60, 2)]

    def test_where_used_limit_truncates(self, service, db):
        conn, _path = db
        # 与 structure 30 同层的另一个父项：structure 70（item 700 使用组件 202）
        conn.execute(
            'INSERT INTO item_structures (id, item_id, usage, alternative_no, '
            'revision, base_qty, base_uom_id, status, valid_from) '
            "VALUES (70, 700, 'production', 1, 'PROD-7', 1, 1, 'active', "
            "'2020-01-01')")
        conn.execute(
            'INSERT INTO item_structure_lines '
            '(id, structure_id, line_no, component_item_id, qty_per, '
            'operation_seq, valid_from) '
            "VALUES (71, 70, 1, 202, 1, 10, '2020-01-01')")
        conn.commit()
        change = _create(service, service.diff_structures(10, 20))

        result = service.where_used(change['id'], limit=1)

        assert result['truncated'] is True
        assert result['limit'] == 1
        assert len(result['parent_structures']) == 1

    def test_where_used_impacts_three_new_sources(self, service, db):
        change = _create(service, service.diff_structures(10, 20))

        result = service.where_used(change['id'])
        impacts = result['impacts']

        assert [impacts[src['key']]['order'] for src in IMPACT_SOURCES] \
            == [1, 2, 3, 4, 5]
        for src in IMPACT_SOURCES:
            segment = impacts[src['key']]
            assert segment['key'] == src['key']
            assert segment['label'] == src['label']
            assert segment['count'] == len(segment['items'])
            assert segment['truncated'] is False

        # 未结采购行：只保留 open 行 + 头非 closed/cancelled
        po = impacts['purchase_order_lines']
        assert po['label'] == '未结采购行'
        assert po['count'] == 1
        assert po['items'][0]['order_no'] == 'PO-OPEN'
        assert po['items'][0]['item_id'] == 201
        assert po['items'][0]['status'] == 'open'

        # 备件需求：只保留 active 作业定义
        req = impacts['work_definition_requirements']
        assert req['count'] == 2
        assert sorted(row['item_id'] for row in req['items']) == [201, 203]
        assert {row['code'] for row in req['items']} == {'WD-ACTIVE'}

        # 库存余额：按物料汇总，仅保留在手或预留 > 0
        inv = impacts['inventory_balances']
        assert inv['count'] == 2
        inv_map = {row['item_id']: row for row in inv['items']}
        assert inv_map[201]['qty_on_hand'] == 15
        assert inv_map[201]['qty_reserved'] == 2
        assert inv_map[203]['qty_on_hand'] == 0
        assert inv_map[203]['qty_reserved'] == 4
        assert 202 not in inv_map

        # 向后兼容：旧顶层键与 impacts 段内容一致
        assert result['parent_structures'] \
            == impacts['parent_structures']['items']
        assert result['work_orders'] == impacts['work_orders']['items']

    def test_where_used_impacts_limit_truncates_per_segment(self, service, db):
        change = _create(service, service.diff_structures(10, 20))

        result = service.where_used(change['id'], limit=1)

        assert result['impacts']['work_definition_requirements']['truncated'] is True
        assert result['impacts']['inventory_balances']['truncated'] is True
        assert result['impacts']['purchase_order_lines']['truncated'] is False

    def test_where_used_unknown_change_404_rule(self, service):
        with pytest.raises(EngineeringChangeError) as exc:
            service.where_used(99999)
        assert exc.value.rule == 'EC_NOT_FOUND'


# ======================================================================
# 契约：IMPACT_SOURCES / STATUSES 与 YAML 单一事实源一致
# ======================================================================
class TestMetadataContract:

    @staticmethod
    def _load(filename):
        path = os.path.join(ROOT, 'meta', 'schemas', filename)
        with open(path, encoding='utf-8') as handle:
            return yaml.safe_load(handle) or {}

    @classmethod
    def _status_values(cls, filename):
        data = cls._load(filename)
        for field in data.get('fields') or []:
            if field.get('id') == 'status':
                return {item.get('value')
                        for item in field.get('enum_values') or []}
        raise AssertionError('%s 未声明 status 枚举' % filename)

    def test_impact_status_filters_exist_in_target_yaml(self):
        assert IMPACT_OPEN_LINE_STATUS in self._status_values(
            'purchase_order_line.yaml')
        assert set(IMPACT_EXCLUDED_ORDER_STATUSES) <= self._status_values(
            'purchase_order.yaml')
        assert IMPACT_ACTIVE_DEFINITION_STATUS in self._status_values(
            'work_definition.yaml')

    def test_change_statuses_and_apply_transition_match_yaml(self):
        data = self._load('engineering_change.yaml')
        status_field = next(
            field for field in data.get('fields') or []
            if field.get('id') == 'status')
        yaml_statuses = {item.get('value')
                         for item in status_field.get('enum_values') or []}
        assert set(STATUSES) == yaml_statuses

        apply_transition = next(
            item for item in data.get('transitions') or []
            if item.get('action') == 'apply')
        assert apply_transition['from'] == ['approved']


# ======================================================================
# API 冒烟：统一响应 + 权限装饰器 + 路由注册
# ======================================================================
class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': '1', 'username': 'admin', 'token_version': 0,
                'permissions': ['*']}


AUTH = {'Authorization': 'Bearer test-token', 'Content-Type': 'application/json'}


@pytest.fixture()
def api_client(monkeypatch, db):
    from flask import Flask
    conn, _path = db
    ec_api.init_service(_DS(conn))
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(ec_api.engineering_change_bp)
    yield app.test_client(), conn
    ec_api._service = None


class TestApi:

    def test_full_route_smoke(self, api_client, monkeypatch):
        client, conn = api_client

        diff = client.post('/api/v1/engineering-changes/diff',
                           json={'source_structure_id': 10,
                                 'target_structure_id': 20}, headers=AUTH)
        assert diff.status_code == 200
        diff_body = diff.get_json()
        assert diff_body['success'] is True
        assert diff_body['data']['summary'] == {'add': 1, 'modify': 1,
                                                'remove': 1}

        monkeypatch.setattr(ec_api, '_actor', lambda: 'creator')
        create = client.post('/api/v1/engineering-changes', json={
            'change_type': 'revise', 'title': 'API 建模', 'reason': 'r',
            'effective_date': EFF, 'project_id': 10,
            'lines': _diff_lines(diff_body['data']),
        }, headers=AUTH)
        assert create.status_code == 200
        created = create.get_json()['data']
        change_id = created['id']
        assert created['status'] == 'draft'

        listed = client.get('/api/v1/engineering-changes', headers=AUTH)
        assert listed.status_code == 200
        assert listed.get_json()['data']['total'] == 1

        detail = client.get('/api/v1/engineering-changes/%s' % change_id,
                            headers=AUTH)
        assert detail.status_code == 200
        assert len(detail.get_json()['data']['lines']) == 3

        for action, actor in (('submit', 'creator'), ('approve', 'approver'),
                              ('apply', 'applier')):
            monkeypatch.setattr(ec_api, '_actor', lambda a=actor: a)
            resp = client.post('/api/v1/engineering-changes/%s/%s'
                               % (change_id, action), json={}, headers=AUTH)
            assert resp.status_code == 200, action
        assert resp.get_json()['data']['status'] == 'applied'

        where_used = client.get(
            '/api/v1/engineering-changes/%s/where-used?depth=2&limit=10'
            % change_id, headers=AUTH)
        assert where_used.status_code == 200
        where_used_data = where_used.get_json()['data']
        assert where_used_data['read_only'] is True
        assert where_used_data['depth'] == 2
        assert where_used_data['limit'] == 10

    def test_reject_requires_reason(self, api_client):
        client, _conn = api_client
        diff = client.post('/api/v1/engineering-changes/diff',
                           json={'source_structure_id': 10,
                                 'target_structure_id': 20}, headers=AUTH)
        created = client.post('/api/v1/engineering-changes', json={
            'change_type': 'revise', 'title': '驳回', 'reason': 'r',
            'effective_date': EFF, 'lines': _diff_lines(diff.get_json()['data']),
        }, headers=AUTH).get_json()['data']
        client.post('/api/v1/engineering-changes/%s/submit' % created['id'],
                    json={}, headers=AUTH)

        resp = client.post('/api/v1/engineering-changes/%s/reject' % created['id'],
                           json={}, headers=AUTH)
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'EC_REJECT_REASON_REQUIRED'

    def test_not_found_maps_404(self, api_client):
        client, _conn = api_client
        resp = client.get('/api/v1/engineering-changes/99999', headers=AUTH)
        assert resp.status_code == 404
        assert resp.get_json()['code'] == 'EC_NOT_FOUND'


# ======================================================================
# AC-G4-15 / 18 / 19 / 21：明细增删改 + 职责分离 + 回溯 + 区间重叠
# ======================================================================
class TestLineCrudAndRules:

    def _in_review(self, service):
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        return change

    def test_update_line_in_review_reverts_to_draft(self, service, db):
        change = self._in_review(service)
        add_row = next(l for l in change['lines'] if l['line_type'] == 'add')

        result = service.update_line(change['id'], add_row['id'], {
            'line_type': 'add',
            'component_item_id': add_row['component_item_id'],
            'target_structure_id': 20,
            'source_structure_id': add_row['source_structure_id'],
            'source_structure_line_id': add_row['source_structure_line_id'],
            'new_qty_per': 5,
            'note': '评审中改量',
        }, actor='tester')

        assert result['status'] == 'draft'
        assert result['submitted_at'] is None
        row = next(l for l in result['lines'] if l['id'] == add_row['id'])
        assert row['new_qty_per'] == 5
        assert row['note'] == '评审中改量'

    def test_add_and_delete_line_only_in_editable_status(self, service, db):
        change = self._in_review(service)
        added = service.add_line(change['id'], {
            'line_type': 'add', 'component_item_id': 202,
            'target_structure_id': 20, 'source_structure_id': 10,
            'source_structure_line_id': 1, 'new_qty_per': 2,
        }, actor='tester')
        assert added['status'] == 'draft'
        new_row = next(l for l in added['lines']
                       if l['component_item_id'] == 202 and l['line_type'] == 'add')

        deleted = service.delete_line(change['id'], new_row['id'], actor='tester')
        assert all(l['id'] != new_row['id'] for l in deleted['lines'])

        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        with pytest.raises(EngineeringChangeError) as exc:
            service.delete_line(change['id'], deleted['lines'][0]['id'],
                                actor='tester')
        assert exc.value.rule == 'EC_STATE_INVALID'

    def test_qty_per_and_fixed_qty_exclusive(self, service, db):
        conn, _path = db
        diff = service.diff_structures(10, 20)

        lines = _diff_lines(diff)
        add = next(l for l in lines if l['line_type'] == 'add')
        add['new_qty_per'] = None
        add['new_fixed_qty'] = None
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(change_type='revise', title='双空', reason='x',
                                  effective_date=EFF, lines=lines, actor='tester')
        assert exc.value.rule == 'EC_QTY_EXCLUSIVE'

        lines = _diff_lines(diff)
        add = next(l for l in lines if l['line_type'] == 'add')
        add['new_qty_per'] = 1
        add['new_fixed_qty'] = 2
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(change_type='revise', title='双填', reason='x',
                                  effective_date=EFF, lines=lines, actor='tester')
        assert exc.value.rule == 'EC_QTY_EXCLUSIVE'

        # apply 前置再校验（历史草稿缺值也不放过）
        change = _create(service, diff)
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        conn.execute(
            "UPDATE engineering_change_lines SET new_qty_per = NULL, "
            "new_fixed_qty = NULL WHERE change_id = ? AND line_type = 'add'",
            (change['id'],))
        conn.commit()
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='applier')
        assert exc.value.rule == 'EC_QTY_EXCLUSIVE'

    def test_sod_creator_cannot_approve(self, service, db):
        change = self._in_review(service)
        with pytest.raises(EngineeringChangeError) as exc:
            service.approve(change['id'], actor='tester')
        assert exc.value.rule == 'EC_SOD_APPROVER'

    def test_sod_applier_must_differ_from_approver(self, service, db):
        change = self._in_review(service)
        service.approve(change['id'], actor='manager')
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='manager')
        assert exc.value.rule == 'EC_SOD_APPLIER'

        applied = service.apply(change['id'], actor='applier')
        assert applied['status'] == 'applied'

    def test_apply_rejects_overlapping_effective_range(self, service, db):
        conn, _path = db
        change = self._in_review(service)
        service.approve(change['id'], actor='manager')

        # 目标结构 20 已有同匹配键（组件 203 / 工序 30）且长期有效
        conn.execute(
            "INSERT INTO item_structure_lines "
            "(structure_id, line_no, component_item_id, qty_per, operation_seq, "
            "valid_from) VALUES (20, 90, 203, 1, 30, '2020-01-01')")
        # 本用例只验证区间重叠：清掉基线，避免先命中 EC_BASELINE_DRIFT
        conn.execute('UPDATE engineering_changes SET baseline_hash = NULL '
                     'WHERE id = ?', (change['id'],))
        conn.commit()

        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='applier')
        assert exc.value.rule == 'EC_LINE_OVERLAP'
        assert _rows(conn, 'SELECT status FROM engineering_changes WHERE id = ?',
                     (change['id'],))[0]['status'] == 'approved'

    def test_backdated_requires_permission(self, service, db):
        past = (date.today() - timedelta(days=2)).isoformat()
        diff = service.diff_structures(10, 20)

        with pytest.raises(EngineeringChangeError) as exc:
            _create(service, diff, effective_date=past)
        assert exc.value.rule == 'EC_EFFECTIVE_DATE_INVALID'

        change = _create(service, diff, effective_date=past,
                         allow_backdated=True)
        assert change['status'] == 'draft'

        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='applier')
        assert exc.value.rule == 'EC_EFFECTIVE_DATE_INVALID'

        applied = service.apply(change['id'], actor='applier',
                                allow_backdated=True)
        assert applied['status'] == 'applied'


class TestLineApi:

    def test_line_crud_routes(self, api_client, monkeypatch):
        client, _conn = api_client
        monkeypatch.setattr(ec_api, '_actor', lambda: 'creator')
        diff = client.post('/api/v1/engineering-changes/diff',
                           json={'source_structure_id': 10,
                                 'target_structure_id': 20}, headers=AUTH)
        created = client.post('/api/v1/engineering-changes', json={
            'change_type': 'revise', 'title': '明细 CRUD', 'reason': 'r',
            'effective_date': EFF,
            'lines': _diff_lines(diff.get_json()['data']),
        }, headers=AUTH).get_json()['data']
        change_id = created['id']
        add_row = next(l for l in created['lines'] if l['line_type'] == 'add')

        put = client.put('/api/v1/engineering-changes/%s/lines/%s'
                         % (change_id, add_row['id']), json={
                             'line_type': 'add',
                             'component_item_id': add_row['component_item_id'],
                             'target_structure_id': 20,
                             'source_structure_id': add_row['source_structure_id'],
                             'source_structure_line_id':
                                 add_row['source_structure_line_id'],
                             'new_qty_per': 6,
                         }, headers=AUTH)
        assert put.status_code == 200
        assert put.get_json()['data']['status'] == 'draft'

        client.post('/api/v1/engineering-changes/%s/submit' % change_id,
                    json={}, headers=AUTH)
        put = client.put('/api/v1/engineering-changes/%s/lines/%s'
                         % (change_id, add_row['id']), json={
                             'line_type': 'add',
                             'component_item_id': add_row['component_item_id'],
                             'target_structure_id': 20,
                             'source_structure_id': add_row['source_structure_id'],
                             'source_structure_line_id':
                                 add_row['source_structure_line_id'],
                             'new_qty_per': 7,
                         }, headers=AUTH)
        assert put.status_code == 200
        assert put.get_json()['data']['status'] == 'draft'  # in_review 改后回草稿

        deleted = client.delete('/api/v1/engineering-changes/%s/lines/%s'
                                % (change_id, add_row['id']), headers=AUTH)
        assert deleted.status_code == 200

        added = client.post('/api/v1/engineering-changes/%s/lines' % change_id,
                            json={
                                'line_type': 'add',
                                'component_item_id': 203,
                                'target_structure_id': 20,
                                'source_structure_id': 10,
                                'source_structure_line_id': 3,
                                'new_qty_per': 2,
                            }, headers=AUTH)
        assert added.status_code == 200
        assert added.get_json()['data']['status'] == 'draft'

    def test_sod_routes(self, api_client, monkeypatch):
        client, _conn = api_client
        monkeypatch.setattr(ec_api, '_actor', lambda: 'creator')
        diff = client.post('/api/v1/engineering-changes/diff',
                           json={'source_structure_id': 10,
                                 'target_structure_id': 20}, headers=AUTH)
        change_id = client.post('/api/v1/engineering-changes', json={
            'change_type': 'revise', 'title': 'SoD', 'reason': 'r',
            'effective_date': EFF,
            'lines': _diff_lines(diff.get_json()['data']),
        }, headers=AUTH).get_json()['data']['id']
        client.post('/api/v1/engineering-changes/%s/submit' % change_id,
                    json={}, headers=AUTH)

        forbidden = client.post('/api/v1/engineering-changes/%s/approve'
                                % change_id, json={}, headers=AUTH)
        assert forbidden.status_code == 403
        assert forbidden.get_json()['code'] == 'EC_SOD_APPROVER'

        monkeypatch.setattr(ec_api, '_actor', lambda: 'approver')
        approved = client.post('/api/v1/engineering-changes/%s/approve'
                               % change_id, json={}, headers=AUTH)
        assert approved.status_code == 200

        forbidden = client.post('/api/v1/engineering-changes/%s/apply'
                                % change_id, json={}, headers=AUTH)
        assert forbidden.status_code == 403
        assert forbidden.get_json()['code'] == 'EC_SOD_APPLIER'

        monkeypatch.setattr(ec_api, '_actor', lambda: 'applier')
        applied = client.post('/api/v1/engineering-changes/%s/apply'
                              % change_id, json={}, headers=AUTH)
        assert applied.status_code == 200
        assert applied.get_json()['data']['status'] == 'applied'


# ======================================================================
# AC-G4-22 能力位元数据化（v1.7 P1-1）
# ======================================================================
class TestChangeTypeCapabilities:

    def test_capabilities_match_metadata_defaults(self, service):
        assert service.change_type_capabilities('new') == {
            'revision_control': False, 'redline_enabled': False,
            'audit_required': True}
        revise = service.change_type_capabilities('revise')
        assert revise['revision_control'] is True
        assert revise['redline_enabled'] is True
        assert service.change_type_capabilities('obsolete')[
            'revision_control'] is False
        with pytest.raises(EngineeringChangeError) as exc:
            service.change_type_capabilities('unknown')
        assert exc.value.rule == 'EC_CHANGE_TYPE_INVALID'

    def test_new_change_rejects_non_add_line(self, service):
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(
                change_type='new', title='首次', reason='x',
                effective_date=EFF,
                lines=[{'line_type': 'modify', 'component_item_id': 200,
                        'target_structure_id': 20}], actor='tester')
        assert exc.value.rule == 'EC_LINE_INVALID'
        assert exc.value.details['allowed_line_types'] == ['add']

    def test_obsolete_change_rejects_add_line(self, service):
        with pytest.raises(EngineeringChangeError) as exc:
            service.create_change(
                change_type='obsolete', title='停用', reason='x',
                effective_date=EFF,
                lines=[{'line_type': 'add', 'component_item_id': 203,
                        'target_structure_id': 20,
                        'source_structure_id': 10,
                        'source_structure_line_id': 3}], actor='tester')
        assert exc.value.rule == 'EC_LINE_INVALID'
        assert exc.value.details['allowed_line_types'] == ['remove']

    def test_add_line_respects_change_type(self, service):
        diff = service.diff_structures(10, 20)
        add_line = next(row for row in _diff_lines(diff)
                        if row['line_type'] == 'add')
        change = service.create_change(
            change_type='new', title='首次', reason='x', effective_date=EFF,
            lines=[add_line], actor='tester')
        with pytest.raises(EngineeringChangeError) as exc:
            service.add_line(change['id'], {'line_type': 'modify'},
                             actor='tester')
        assert exc.value.rule == 'EC_LINE_INVALID'
        assert exc.value.details['allowed_line_types'] == ['add']


# ======================================================================
# AC-G4-23 生效日排期唯一性（v1.7 P1-2）
# ======================================================================
class TestEffectiveDateConflict:

    @staticmethod
    def _add_line(**overrides):
        line = {
            'line_type': 'add', 'target_structure_id': 20,
            'source_structure_id': 10, 'source_structure_line_id': 3,
            'component_item_id': 203, 'operation_seq': 30,
            'new_qty_per': 1,
        }
        line.update(overrides)
        return line

    def _drive(self, service, lines, effective_date=EFF):
        change = service.create_change(
            change_type='revise', title='排期', reason='x',
            effective_date=effective_date, lines=lines, actor='tester')
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        return change

    def test_same_day_conflict_and_adjacent_allowed(self, service):
        adjacent_day = (date.today() + timedelta(days=6)).isoformat()
        first = self._drive(service, [self._add_line(new_valid_to=adjacent_day)])
        service.apply(first['id'], actor='applier')

        conflict = self._drive(service, [self._add_line()])
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(conflict['id'], actor='applier')
        assert exc.value.rule == 'EC_EFFECTIVE_DATE_CONFLICT'
        service.cancel(conflict['id'], actor='manager', reason='改期')

        adjacent = self._drive(service, [self._add_line()],
                               effective_date=adjacent_day)
        applied = service.apply(adjacent['id'], actor='applier')
        assert applied['status'] == 'applied'


# ======================================================================
# AC-G4-25 基线漂移（v1.7 P1-4）
# ======================================================================
class TestBaselineDrift:

    def test_migration_columns(self, db):
        _conn, path = db
        assert v462.verify(path)['ok']

    def test_approve_detects_target_drift(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        # 提交评审后目标结构行被并发改动
        conn.execute('UPDATE item_structure_lines SET qty_per = 2 WHERE id = 12')
        conn.commit()
        with pytest.raises(EngineeringChangeError) as exc:
            service.approve(change['id'], actor='manager')
        assert exc.value.rule == 'EC_BASELINE_DRIFT'

    def test_apply_detects_drift_after_approval(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        conn.execute('UPDATE item_structure_lines SET qty_per = 2 WHERE id = 12')
        conn.commit()
        with pytest.raises(EngineeringChangeError) as exc:
            service.apply(change['id'], actor='applier')
        assert exc.value.rule == 'EC_BASELINE_DRIFT'

    def test_legacy_null_baseline_skips(self, service, db):
        conn, _path = db
        change = _create(service, service.diff_structures(10, 20))
        service.submit(change['id'], actor='tester')
        conn.execute('UPDATE engineering_changes SET baseline_hash = NULL '
                     'WHERE id = ?', (change['id'],))
        conn.commit()
        approved = service.approve(change['id'], actor='manager')
        assert approved['status'] == 'approved'


# ======================================================================
# AC-G4-30 到期批量应用（v1.9 P2-1）
# ======================================================================
class TestAutoApplyDue:

    def _approved(self, service, *, effective_date=None, src=10, tgt=20):
        diff = service.diff_structures(src, tgt)
        change = _create(service, diff, effective_date=effective_date or EFF)
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        return change

    def _status(self, conn, change_id):
        return _rows(conn, 'SELECT status, is_auto_apply FROM engineering_changes '
                           'WHERE id = ?', (change_id,))[0]

    def test_migration_column_and_verify(self, db):
        _conn, path = db
        assert v463.verify(path)['ok']
        assert v463.migrate(path) is True  # 幂等

    def test_set_auto_apply_guard_and_audit(self, service, db):
        conn, _path = db
        change = self._approved(service, effective_date=date.today().isoformat())

        updated = service.set_auto_apply(change['id'], True, actor='applier')
        assert updated['is_auto_apply'] == 1
        events = _rows(conn, 'SELECT payload FROM change_events WHERE object_id = ?',
                       (change['id'],))
        assert any('auto_apply_toggle' in (row['payload'] or '') for row in events)

        service.apply(change['id'], actor='applier')
        with pytest.raises(EngineeringChangeError) as exc:
            service.set_auto_apply(change['id'], False, actor='applier')
        assert exc.value.rule == 'EC_STATE_INVALID'

    def test_apply_due_only_due_flagged_and_idempotent(self, service, db):
        conn, _path = db
        today = date.today().isoformat()
        due = self._approved(service, effective_date=today)
        service.set_auto_apply(due['id'], True, actor='applier')

        # 另两单用 40→30，避免与 due 的目标结构竞争（apply 会拒绝 competing approved）
        future = self._approved(service, effective_date=EFF, src=40, tgt=30)
        service.set_auto_apply(future['id'], True, actor='applier')

        unflagged = self._approved(service, effective_date=today, src=40, tgt=30)

        result = service.apply_due(as_of=today)
        assert result['scanned'] == 1
        assert [row['id'] for row in result['applied']] == [due['id']]
        assert self._status(conn, due['id'])['status'] == 'applied'
        assert self._status(conn, future['id'])['status'] == 'approved'
        assert self._status(conn, unflagged['id'])['status'] == 'approved'

        again = service.apply_due(as_of=today)
        assert again['scanned'] == 0
        assert again['applied'] == []

    def test_apply_due_dry_run_writes_nothing(self, service, db):
        conn, _path = db
        today = date.today().isoformat()
        change = self._approved(service, effective_date=today)
        service.set_auto_apply(change['id'], True, actor='applier')

        result = service.apply_due(as_of=today, dry_run=True)
        assert [row['id'] for row in result['would_apply']] == [change['id']]
        assert result['applied'] == []
        assert self._status(conn, change['id'])['status'] == 'approved'

    def test_apply_due_failure_isolation(self, service, db, monkeypatch):
        conn, _path = db
        today = date.today().isoformat()
        first = self._approved(service, effective_date=today)
        second = self._approved(service, effective_date=today, src=40, tgt=30)
        service.set_auto_apply(first['id'], True, actor='applier')
        service.set_auto_apply(second['id'], True, actor='applier')

        real_apply = service.apply

        def flaky(change_id, **kwargs):
            if change_id == first['id']:
                raise EngineeringChangeError('模拟失败', 'EC_BOOM')
            return real_apply(change_id, **kwargs)

        monkeypatch.setattr(service, 'apply', flaky)
        result = service.apply_due(as_of=today)
        assert [row['id'] for row in result['failed']] == [first['id']]
        assert result['failed'][0]['rule'] == 'EC_BOOM'
        assert [row['id'] for row in result['applied']] == [second['id']]
        assert self._status(conn, first['id'])['status'] == 'approved'

    def test_apply_due_backdated_requires_allow(self, service, db):
        conn, _path = db
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        diff = service.diff_structures(10, 20)
        change = _create(service, diff, effective_date=yesterday,
                         allow_backdated=True)
        service.submit(change['id'], actor='tester')
        service.approve(change['id'], actor='manager')
        service.set_auto_apply(change['id'], True, actor='applier')

        blocked = service.apply_due(as_of=date.today().isoformat())
        assert blocked['failed'][0]['rule'] == 'EC_EFFECTIVE_DATE_INVALID'
        assert self._status(conn, change['id'])['status'] == 'approved'

        allowed = service.apply_due(as_of=date.today().isoformat(),
                                    allow_backdated=True)
        assert [row['id'] for row in allowed['applied']] == [change['id']]
        assert self._status(conn, change['id'])['status'] == 'applied'

    def test_auto_apply_route(self, api_client, monkeypatch):
        client, conn = api_client
        diff = client.post('/api/v1/engineering-changes/diff',
                           json={'source_structure_id': 10,
                                 'target_structure_id': 20}, headers=AUTH)
        monkeypatch.setattr(ec_api, '_actor', lambda: 'creator')
        created = client.post('/api/v1/engineering-changes', json={
            'change_type': 'revise', 'title': '开关', 'reason': 'r',
            'effective_date': EFF, 'lines': _diff_lines(diff.get_json()['data']),
        }, headers=AUTH).get_json()['data']

        monkeypatch.setattr(ec_api, '_actor', lambda: 'applier')
        resp = client.put('/api/v1/engineering-changes/%s/auto-apply'
                          % created['id'], json={'enabled': True}, headers=AUTH)
        assert resp.status_code == 200
        assert resp.get_json()['data']['is_auto_apply'] == 1
        assert _rows(conn, 'SELECT is_auto_apply FROM engineering_changes '
                           'WHERE id = ?', (created['id'],))[0]['is_auto_apply'] == 1
