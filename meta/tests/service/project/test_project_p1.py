# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：项目对象 P1 测试直连 SQLite 临时库，PG 下模块级 skip
# ALLOW_RAW_SQL: 批228 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""项目对象 P1（AC-01 / AC-02 / AC-03）

依据:
  docs/specs/spec-unified-demand-execution-milestone-2026-10-31.md §0.1 P1
  docs/specs/spec-project-type-object-model-research-2026-10-31.md §6

【本文件守什么】
  AC-01 项目是一等对象: projects 表、业务键 project_no 不可改、类型走
        type_definitions(scope_bo='project' + level='header')、状态枚举、
        只有 budget_amount 一个金额字段（I1）
  AC-02 三处可空挂载: sales_orders / sales_order_lines / sales_order_schedules 的
        project_id 可空 + 索引声明；为空时旧链路行为不变（不进入任一聚合段）
  AC-03 项目 360 只读聚合: ProjectOverviewService 原样返回三处金额，不重算、
        不复制；订单行的 hierarchy.parent_field 仍是 order_id（不被项目改写）
        360 页签共四段（销售订单 / 订单行 / 计划行 / 工单，工单段由 P2 B1 追加）

迁移用例另起一组：v172 建表 / 补列 / 建索引 / 权限 / 菜单，复跑幂等，回滚可逆。

建库一律走 factories 的 create_tables / seed_row（conftest 的裸 SQL 守卫
会把含裸 DML 的测试文件整体 skip）。
"""
import logging
import os
import shutil
import sqlite3
import sys

import pytest
from meta.tests import test_db_support as _b227_tds
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core.datasource import get_data_source  # noqa: E402
from meta.core.feature_flags import set_flag  # noqa: E402
from meta.core.models import registry  # noqa: E402
from meta.core.schema_generator import SchemaGenerator  # noqa: E402
from meta.migrations.v172__project_object_p1 import (  # noqa: E402
    INDEXES,
    MOUNT_TABLES,
    PERMISSIONS,
    PROJECT_MENU,
    PROJECT_TABLE,
    migrate,
    rollback,
    verify,
)
from meta.migrations.v174__project_type_seed import (  # noqa: E402
    LEVEL as SEED_LEVEL,
    PROJECT_TYPES,
    SCOPE_BO as SEED_SCOPE_BO,
    migrate as seed_migrate,
    rollback as seed_rollback,
    verify as seed_verify,
)
from meta.services.project_overview_service import (  # noqa: E402
    ProjectNotFound,
    ProjectOverviewService,
)
from meta.tests.factories._pricing_p2_helpers import (  # noqa: E402
    create_tables,
    seed_row,
)

SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")

# 声明文件 -> 物理表
MOUNT_YAML = {
    'sales_order': 'sales_orders',
    'sales_order_line': 'sales_order_lines',
    'sales_order_schedule': 'sales_order_schedules',
}

PROJECT_INDEX_NAMES = tuple(
    name for name, table, _sql in INDEXES if table == PROJECT_TABLE
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 项目对象 P1 测试直连 SQLite 临时库，PG 下模块级 skip'),
]


def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + ".yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get("fields") or []:
        if f.get("id") == field_id:
            return f
    return None


def _reload_quietly():
    logging.disable(logging.CRITICAL)
    try:
        registry.reload(SCHEMA_DIR)
    finally:
        logging.disable(logging.NOTSET)


# ─────────────────────────────────────────────────────────────────────────────
# AC-01 声明层
# ─────────────────────────────────────────────────────────────────────────────

class TestProjectDeclaration:

    def test_business_identity(self):
        raw = _load_raw('project')
        assert raw['table_name'] == 'projects'
        assert raw['display_name_field'] == 'name'
        assert raw['semantics']['business_key'] == ['project_no']
        assert raw['deletion_policy']['mode'] == 'restrict'

    def test_project_no_is_required_unique_immutable(self):
        field = _field(_load_raw('project'), 'project_no')
        assert field is not None
        assert field['required'] is True
        assert field['unique'] is True
        assert field['max_length'] == 30
        assert field['semantics']['immutable'] is True

    def test_type_is_immutable_after_create(self):
        """类型锁定：对齐 SAP / Oracle —— 类型选定后不可改（选错只能重建）。"""
        field = _field(_load_raw('project'), 'project_type_id')
        assert field['semantics']['immutable'] is True

    def test_type_walks_type_definitions_not_enum_column(self):
        """D2: 项目类型走 type_definitions(scope_bo='project' + level='header')。"""
        field = _field(_load_raw('project'), 'project_type_id')
        assert field['required'] is True
        source = field['value_help']['source']
        assert source['target_bo'] == 'type_definition'
        assert source['value_filter'] == {
            'scope_bo': 'project', 'level': 'header', 'status': 'active'}
        assert field['ui']['relation'] == 'type_definition'
        # 不新增枚举列：project_type_id 没有 enum_values
        assert 'enum_values' not in field

    def test_status_enum_starts_from_draft(self):
        field = _field(_load_raw('project'), 'status')
        values = [e['value'] for e in field['enum_values']]
        assert values == ['draft', 'active', 'inactive', 'pending_close',
                          'closed', 'cancelled']
        assert field['default'] == 'draft'
        initial = [e for e in field['enum_values'] if e.get('is_initial')]
        assert len(initial) == 1 and initial[0]['value'] == 'draft'

    def test_only_budget_amount_holds_money(self):
        """I1: 金额只在 SO / line / schedule，项目仅保留预算额度。"""
        fields = _load_raw('project')['fields']
        money = [f['id'] for f in fields if 'amount' in f['id']]
        assert money == ['budget_amount']
        for forbidden in ('net_amount', 'tax_amount', 'total_amount',
                          'discount_amount', 'contract_amount'):
            assert _field({'fields': fields}, forbidden) is None
        budget = _field({'fields': fields}, 'budget_amount')
        assert budget['nullable'] is True
        assert {'type': 'numeric_range', 'decimal_places': 4} in budget['constraints']

    def test_org_required_links_optional(self):
        fields = _load_raw('project')['fields']
        assert _field({'fields': fields}, 'org_id')['required'] is True
        assert _field({'fields': fields}, 'customer_account_id')['nullable'] is True
        assert _field({'fields': fields}, 'manager_user_id')['nullable'] is True

    def test_relations_and_indexes_declared(self):
        raw = _load_raw('project')
        relations = {r['id']: r for r in raw['relations']}
        assert relations['project_to_type_definition']['source_field'] == 'project_type_id'
        assert relations['project_to_type_definition']['target'] == 'type_definition'
        indexes = {i['name']: i for i in raw['indexes']}
        assert set(PROJECT_INDEX_NAMES) == set(indexes)
        assert indexes['uidx_project_no']['unique'] is True
        assert indexes['idx_project_org_status']['fields'] == ['org_id', 'status']

    def test_ui_declares_list_form_and_360_child_section(self):
        ui = _load_raw('project')['ui_view_config']
        assert ui['skip_auto_menu'] is True
        columns = [c['field'] for c in ui['list']['columns']]
        assert {'project_no', 'name', 'project_type_id', 'status'} <= set(columns)
        form_fields = [
            f for section in ui['form']['sections']
            for column in section['columns']
            for f in column['fields']
        ]
        assert 'project_no' in form_fields and 'budget_amount' in form_fields

        # 360 五段均按 project_id 原生过滤，零前端组件（AC-03；工单段由 P2 B1 追加，
        # 交货单段由 G6 追加）
        children = ui['child_sections']
        assert [c['child_object'] for c in children] == [
            'sales_order', 'sales_order_line', 'sales_order_schedule', 'work_order',
            'shipment']
        for child in children:
            assert child['readonly'] is True
            assert child['enableAutoCrud'] is False
            assert child['useMetaList'] is True
            assert child['display'] == 'tab'
            assert child['pageSize'] == 20

    def test_permission_codes_match_migration(self):
        declared = _load_raw('project')['category_config']
        # v249 把存量双段码 project:project_* 收敛为单段码 project:*，
        # 这里对 v172 的历史声明做同样的归一化再比对。
        expected = {p[0].replace('project:project_', 'project:') for p in PERMISSIONS}
        assert declared['create_permission'] in expected
        assert declared['update_permission'] in expected
        assert declared['delete_permission'] in expected
        assert all(c.startswith('project:') and not c.startswith('project:project_')
                   for c in expected)

    def test_audit_aspect_declared(self):
        """对象原则 7.1：审计切面复用，created_by / updated_by 不再手写。"""
        raw = _load_raw('project')
        assert raw['aspects'] == ['audit_aspect']

    def test_state_transition_rules_are_declarative(self):
        """对象原则 7.3：状态流转由 rules 声明，服务层不硬编码状态判断。"""
        rules = _load_raw('project')['rules']
        assert {r['type'] for r in rules} == {'state_transition'}
        assert {r['state_field'] for r in rules} == {'status'}
        transitions = {
            (r['id'], tuple(r['from_states']), r['to_state']) for r in rules
        }
        assert transitions == {
            ('activate_project', ('draft', 'inactive'), 'active'),
            ('deactivate_project', ('active',), 'inactive'),
            ('complete_project', ('active',), 'pending_close'),
            ('close_project', ('pending_close',), 'closed'),
            ('reopen_project', ('pending_close',), 'active'),
            ('cancel_project', ('draft', 'active'), 'cancelled'),
        }
        for rule in rules:
            assert rule['triggers'] == ['before_update']
            assert rule['ui_hints']['label']

    def test_generated_ddl_matches_migration_table(self):
        _reload_quietly()
        mo = registry.get('project')
        assert mo is not None
        sql = SchemaGenerator("sqlite").generate_create_table(mo)
        assert 'projects' in sql
        assert 'project_no' in sql and 'budget_amount' in sql
        assert 'FOREIGN KEY (project_type_id) REFERENCES type_definitions(id)' in sql
        # 审计列传来源与 v172 迁移对齐（YAML 与 DDL 不得双源漂移）
        for column in ('created_by', 'updated_by', 'created_at', 'updated_at'):
            assert column + ' ' in sql, column
        assert mo.table_name == PROJECT_TABLE


# ─────────────────────────────────────────────────────────────────────────────
# AC-02 三处可空挂载
# ─────────────────────────────────────────────────────────────────────────────

class TestMountDeclaration:

    def test_each_mount_is_nullable_and_points_to_project(self):
        for bo_id, table in MOUNT_YAML.items():
            raw = _load_raw(bo_id)
            field = _field(raw, 'project_id')
            assert field is not None, bo_id
            assert field['nullable'] is True, bo_id
            assert field['value_help']['source']['target_bo'] == 'project', bo_id
            assert field['ui']['relation'] == 'project', bo_id
            assert field['ui']['multiple'] is False, bo_id

    def test_mount_indexes_declared(self):
        expected = {
            'sales_order': 'idx_sales_order_project',
            'sales_order_line': 'idx_sales_order_line_project',
            'sales_order_schedule': 'idx_schedule_project',
        }
        for bo_id, index_name in expected.items():
            indexes = {i['name']: i for i in _load_raw(bo_id)['indexes']}
            assert indexes[index_name]['fields'] == ['project_id'], bo_id

    def test_order_line_hierarchy_still_order_id(self):
        """AC-02: 订单行的父键不能被项目改写，否则订单详情页签会串数据。"""
        raw = _load_raw('sales_order_line')
        assert raw['hierarchy']['parent_field'] == 'order_id'
        assert raw['hierarchy']['enabled'] is True

    def test_mount_tables_covered_by_migration(self):
        assert set(MOUNT_TABLES) == set(MOUNT_YAML.values())


# ─────────────────────────────────────────────────────────────────────────────
# 迁移 v172
# ─────────────────────────────────────────────────────────────────────────────

# 最小骨架表: 模拟 P1 之前（没有 project_id 列）的存量库
_LEGACY_MOUNT_DDL = (
    """CREATE TABLE {0} (id INTEGER PRIMARY KEY)""",
)

_PERMISSIONS_DDL = """
CREATE TABLE permissions (
    code TEXT PRIMARY KEY, name TEXT, resource_type TEXT, action TEXT
)
"""

_MENUS_DDL = """
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, bo_bindings TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT, color TEXT,
    description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER
)
"""

_MENU_PERMISSIONS_DDL = """
CREATE TABLE menu_permissions (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER,
    data_permission_hint TEXT
)
"""


def _columns(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table))}
    finally:
        conn.close()


def _tables(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _scalar(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _build_legacy_db(path, with_menus=False):
    conn = sqlite3.connect(str(path))
    try:
        for table in MOUNT_TABLES:
            conn.execute(_LEGACY_MOUNT_DDL[0].format(table))
        if with_menus:
            conn.executescript(_PERMISSIONS_DDL)
            conn.executescript(_MENUS_DDL)
            conn.executescript(_MENU_PERMISSIONS_DDL)
        conn.commit()
    finally:
        conn.close()
    return path


class TestMigration:

    def test_migrate_builds_table_mounts_and_indexes(self, tmp_path):
        db = _build_legacy_db(tmp_path / 'p1_legacy.db')
        assert migrate(db) is True
        assert verify(db) is True

        assert PROJECT_TABLE in _tables(db)
        project_cols = _columns(db, PROJECT_TABLE)
        assert {'project_no', 'name', 'project_type_id', 'status', 'org_id',
                'customer_account_id', 'manager_user_id', 'start_date',
                'end_date', 'budget_amount', 'currency_id'} <= project_cols

        for table in MOUNT_TABLES:
            assert 'project_id' in _columns(db, table), table

    def test_migrate_is_idempotent(self, tmp_path):
        db = _build_legacy_db(tmp_path / 'p1_twice.db')
        assert migrate(db) is True
        assert migrate(db) is True
        assert verify(db) is True

        conn = sqlite3.connect(str(db))
        try:
            for name, table, _sql in INDEXES:
                assert conn.execute(
                    "SELECT COUNT(1) FROM sqlite_master "
                    "WHERE type='index' AND name=?", (name,)).fetchone()[0] == 1
            assert conn.execute(
                "SELECT COUNT(1) FROM sqlite_master "
                "WHERE type='table' AND name=?", (PROJECT_TABLE,)).fetchone()[0] == 1
        finally:
            conn.close()

    def test_migrate_writes_permissions_and_menu(self, tmp_path):
        db = _build_legacy_db(tmp_path / 'p1_menu.db', with_menus=True)
        assert migrate(db) is True
        assert verify(db) is True

        for code, _name, resource_type, _action in PERMISSIONS:
            assert _scalar(db, 'SELECT code FROM permissions WHERE code=?',
                           (code,)) == code
            assert _scalar(db, 'SELECT resource_type FROM permissions WHERE code=?',
                           (code,)) == resource_type

        menu = PROJECT_MENU
        assert _scalar(db, 'SELECT is_active FROM menus WHERE menu_code=?',
                       (menu['menu_code'],)) == 1
        assert _scalar(db, 'SELECT menu_path FROM menus WHERE menu_code=?',
                       (menu['menu_code'],)) == menu['menu_path']
        assert _scalar(db, 'SELECT parent_menu FROM menus WHERE menu_code=?',
                       (menu['menu_code'],)) == 'sales'
        assert _scalar(db, 'SELECT bo_bindings FROM menus WHERE menu_code=?',
                       (menu['menu_code'],)) is not None
        assert _scalar(db, 'SELECT menu_code FROM menu_permissions WHERE menu_code=?',
                       (menu['menu_code'],)) == menu['menu_code']

    def test_verify_fails_before_migrate(self, tmp_path):
        db = _build_legacy_db(tmp_path / 'p1_empty.db')
        assert verify(db) is False

    def test_rollback_drops_table_keeps_mount_columns(self, tmp_path):
        db = _build_legacy_db(tmp_path / 'p1_rollback.db')
        assert migrate(db) is True
        assert rollback(db) is True

        assert PROJECT_TABLE not in _tables(db)
        for table in MOUNT_TABLES:
            assert 'project_id' in _columns(db, table), table
        assert verify(db) is False


# ─────────────────────────────────────────────────────────────────────────────
# AC-03 项目 360 只读聚合
# ─────────────────────────────────────────────────────────────────────────────

def _build_project_db(path):
    """真实 YAML 建表 + 播种：1 个项目有单，1 个项目空，3 张未归集单据。"""
    conn = sqlite3.connect(str(path))
    try:
        # shipment 自 2026-11-19 起是 deliveries 的只读视图（视图内引用
        # type_definitions），因此先建物理表 delivery 与 type_definition。
        create_tables(conn, ['project', 'sales_order', 'sales_order_line',
                             'sales_order_schedule', 'sales_order_billing_plan',
                             'work_order', 'type_definition', 'delivery',
                             'shipment'])
        seed_row(conn, 'projects', id=1, project_no='PRJ-001', name='项目甲',
                 project_type_id=7, status='active', org_id=3,
                 customer_account_id=5, budget_amount=1000.5)
        seed_row(conn, 'projects', id=2, project_no='PRJ-002', name='项目乙',
                 project_type_id=7, status='draft', org_id=3)
        seed_row(conn, 'projects', id=3, project_no='PRJ-003', name='项目丙',
                 project_type_id=7, status='inactive', org_id=3)

        seed_row(conn, 'sales_orders', id=11, order_no='SO-001',
                 order_date='2026-01-10', status='confirmed',
                 customer_account_id=5, net_amount=12345.67, project_id=1)
        seed_row(conn, 'sales_orders', id=12, order_no='SO-002',
                 order_date='2026-03-01', status='draft',
                 customer_account_id=5, net_amount=99.99, project_id=1)
        # AC-02: 未归集订单（project_id 为空）不得进入任何项目 360
        seed_row(conn, 'sales_orders', id=13, order_no='SO-003',
                 order_date='2026-02-01', status='confirmed',
                 customer_account_id=5, net_amount=555.55, project_id=None)

        seed_row(conn, 'sales_order_lines', id=21, order_id=11, line_no=10,
                 qty=10, unit_price=1234.567, net_amount=12345.67, project_id=1)
        seed_row(conn, 'sales_order_lines', id=22, order_id=12, line_no=20,
                 qty=1, unit_price=99.99, net_amount=99.99, project_id=1)
        seed_row(conn, 'sales_order_lines', id=23, order_id=13, line_no=10,
                 qty=1, unit_price=555.55, net_amount=555.55, project_id=None)

        seed_row(conn, 'sales_order_schedules', id=31, order_id=11, line_id=21,
                 schedule_no='S1', schedule_kind='delivery',
                 promised_date='2026-02-01', promised_qty=10,
                 billing_percent=100, project_id=1)
        seed_row(conn, 'sales_order_schedules', id=32, order_id=13, line_id=23,
                 schedule_no='S1', schedule_kind='delivery',
                 promised_date='2026-02-20', promised_qty=1,
                 billing_percent=100, project_id=None)

        # T13b：flag on 时 billing 期次来自新表（项目归集经订单行 project_id）
        seed_row(conn, 'sales_order_billing_plans', id=61, order_line_id=21,
                 plan_no=1, billing_basis='percent', billing_percent=50,
                 billing_amount=6172.835, due_date='2026-02-05',
                 billing_status='planned', billed_amount=0, tenant_id=1)
        seed_row(conn, 'sales_order_billing_plans', id=62, order_line_id=23,
                 plan_no=1, billing_basis='percent', billing_percent=100,
                 billing_amount=555.55, due_date='2026-02-25',
                 billing_status='planned', billed_amount=0, tenant_id=1)

        # P2 B1：工单按 project_id 进入 360（空值不归集）
        seed_row(conn, 'work_orders', id=41, work_order_no='WO-001',
                 order_type='service', order_id=11, order_line_id=21,
                 status='New', severity='high', project_id=1,
                 opened_at='2026-02-02 09:00:00')
        seed_row(conn, 'work_orders', id=42, work_order_no='WO-002',
                 order_type='production', order_id=11, order_line_id=21,
                 status='New', project_id=1,
                 opened_at='2026-01-20 09:00:00')
        seed_row(conn, 'work_orders', id=43, work_order_no='WO-003',
                 order_type='service', order_id=13, order_line_id=23,
                 status='New', severity='low', project_id=None,
                 opened_at='2026-02-10 09:00:00')

        # G6：交货单按 project_id 进入 360（空值不归集），planned_date 倒序。
        # 物理表是 deliveries（doc_type='sales_delivery'），shipments 视图映射
        # planned_date → planned_ship_date。
        seed_row(conn, 'deliveries', id=51, delivery_no='DN-001', order_id=11,
                 doc_type='sales_delivery', project_id=1, status='draft',
                 planned_date='2026-02-10')
        seed_row(conn, 'deliveries', id=52, delivery_no='DN-002', order_id=11,
                 doc_type='sales_delivery', project_id=1, status='released',
                 planned_date='2026-01-15')
        seed_row(conn, 'deliveries', id=53, delivery_no='DN-003', order_id=13,
                 doc_type='sales_delivery', project_id=None, status='draft',
                 planned_date='2026-03-05')
        conn.commit()
    finally:
        conn.close()
    return path


@pytest.fixture(scope='module')
def _project_db_template(tmp_path_factory):
    """9 张表 + 播种的建库模板（模块内只建一次）。

    [TEST-EFF 2026-12-12] 原先每个 360 用例都走一遍 YAML → DDL + 播种
    （约 0.7–2.0s/例），改为模板 + 文件拷贝，用例间仍是独立库文件。
    """
    path = _build_project_db(
        tmp_path_factory.mktemp('p1_overview_tpl') / 'p1_overview.db')
    return path


@pytest.fixture()
def overview(tmp_path, _project_db_template):
    path = tmp_path / 'p1_overview.db'
    shutil.copyfile(str(_project_db_template), str(path))
    ds = get_data_source('sqlite', database=str(path))
    try:
        yield ProjectOverviewService(ds), path
    finally:
        ds.disconnect()


@pytest.fixture()
def split_billing_on():
    set_flag('oms_split_billing', True)
    try:
        yield
    finally:
        set_flag('oms_split_billing', False)


class TestProjectOverview:

    def test_project_fields_passed_through(self, overview):
        svc, _path = overview
        data = svc.overview(1)
        assert data['readonly'] is True
        project = data['project']
        assert project['project_no'] == 'PRJ-001'
        assert project['status'] == 'active'
        assert project['budget_amount'] == pytest.approx(1000.5)

    def test_sales_orders_filtered_by_project_and_sorted(self, overview):
        svc, _path = overview
        data = svc.overview(1)
        section = data['sales_orders']
        assert section['total'] == 2
        assert [o['order_no'] for o in section['items']] == ['SO-002', 'SO-001']
        # 不重算：金额原样透传
        by_no = {o['order_no']: o for o in section['items']}
        assert by_no['SO-001']['net_amount'] == pytest.approx(12345.67)
        assert by_no['SO-002']['net_amount'] == pytest.approx(99.99)

    def test_lines_and_schedules_filtered_by_project(self, overview):
        svc, _path = overview
        data = svc.overview(1)
        lines = data['sales_order_lines']
        assert lines['total'] == 2
        assert {l['id'] for l in lines['items']} == {21, 22}
        schedules = data['sales_order_schedules']
        assert schedules['total'] == 1
        assert schedules['items'][0]['id'] == 31
        # billing_amount 是 computed 字段（不落库）：接口只透传 billing_percent /
        # billing_fixed_amount（二选一），金额由调用方派生
        assert schedules['items'][0]['billing_percent'] == pytest.approx(100)
        assert schedules['items'][0]['billing_fixed_amount'] is None
        assert 'billing_amount' not in schedules['items'][0]

    def test_unmounted_documents_excluded(self, overview):
        """AC-02: project_id 为空的订单 / 行 / 计划行 / 工单 / 交货单不出现在项目 360。"""
        svc, _path = overview
        data = svc.overview(1)
        assert 13 not in {o['id'] for o in data['sales_orders']['items']}
        assert 23 not in {l['id'] for l in data['sales_order_lines']['items']}
        assert 32 not in {s['id'] for s in data['sales_order_schedules']['items']}
        assert 43 not in {w['id'] for w in data['work_orders']['items']}
        assert 53 not in {s['id'] for s in data['shipments']['items']}

    def test_split_billing_flag_off_ignores_new_table(self, overview):
        """T13b：flag off 时仍只读旧表，新表期次不进入 360。"""
        svc, _path = overview
        section = svc.overview(1)['sales_order_schedules']
        assert section['total'] == 1
        assert {s['id'] for s in section['items']} == {31}

    def test_split_billing_flag_on_reads_plans_from_new_table(
            self, overview, split_billing_on):
        """T13b：flag on 时旧表仅保留非 billing 行，billing 期次经订单行归集。"""
        svc, _path = overview
        section = svc.overview(1)['sales_order_schedules']
        assert section['total'] == 2
        by_id = {s['id']: s for s in section['items']}
        assert set(by_id) == {31, 61}
        assert by_id[31]['schedule_kind'] == 'delivery'
        plan = by_id[61]
        assert plan['schedule_kind'] == 'billing'
        assert plan['order_id'] == 11
        assert plan['line_id'] == 21
        assert plan['schedule_no'] == 1
        assert plan['promised_date'] == '2026-02-05'
        assert plan['promised_qty'] is None
        assert plan['billing_percent'] == pytest.approx(50)
        assert plan['status'] == 'planned'
        # 未归集（行 project_id 为空）的新表期次不进入 360
        assert 62 not in by_id

    def test_work_orders_filtered_by_project_and_sorted(self, overview):
        """P2 B1：工单段按 project_id 归集，opened_at 倒序，金额字段一个都不透传。"""
        svc, _path = overview
        section = svc.overview(1)['work_orders']
        assert section['total'] == 2
        assert [w['work_order_no'] for w in section['items']] == ['WO-001', 'WO-002']
        for item in section['items']:
            assert set(item) == {'id', 'work_order_no', 'order_type', 'status',
                                 'severity', 'schedule_id', 'opened_at', 'resolved_at'}

    def test_shipments_filtered_by_project_and_sorted(self, overview):
        """G6：交货单段按 project_id 归集，planned_ship_date 倒序，金额一个都不透传。"""
        svc, _path = overview
        section = svc.overview(1)['shipments']
        assert section['total'] == 2
        assert [s['delivery_no'] for s in section['items']] == ['DN-001', 'DN-002']
        for item in section['items']:
            assert set(item) == {'id', 'delivery_no', 'order_id', 'status',
                                 'planned_ship_date', 'actual_ship_date', 'tracking_no'}

    def test_project_without_documents_returns_empty_sections(self, overview):
        svc, _path = overview
        data = svc.overview(2)
        assert data['project']['project_no'] == 'PRJ-002'
        for key in ('sales_orders', 'sales_order_lines', 'sales_order_schedules',
                    'work_orders', 'shipments'):
            assert data[key] == {'items': [], 'total': 0}

    def test_limit_truncates_items_but_keeps_total(self, overview):
        svc, _path = overview
        data = svc.overview(1, limit=1)
        assert len(data['sales_orders']['items']) == 1
        assert data['sales_orders']['total'] == 2

    def test_missing_project_raises(self, overview):
        svc, _path = overview
        with pytest.raises(ProjectNotFound):
            svc.overview(999)


# ─────────────────────────────────────────────────────────────────────────────
# v174 项目类型种子（P1 出口：类型下拉不能为空）
# ─────────────────────────────────────────────────────────────────────────────

_SEED_TYPE_DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    scope_bo VARCHAR(40) NOT NULL,
    level VARCHAR(20) NOT NULL,
    line_category VARCHAR(40),
    document_category VARCHAR(40),
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    delivery_relevant INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME
)
"""

_SEED_PROJECTS_DDL = """
CREATE TABLE projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_type_id INTEGER
)
"""


def _build_type_db(path):
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_SEED_TYPE_DDL)
        conn.executescript(_SEED_PROJECTS_DDL)
        conn.commit()
    finally:
        conn.close()
    return path


def _type_status(path, code):
    return _scalar(
        path,
        'SELECT status FROM type_definitions '
        'WHERE scope_bo = ? AND level = ? AND code = ?',
        ('project', 'header', code))


class TestProjectTypeSeed:
    """v174：播种 SAP 四分项目类型，保证新建项目时类型下拉非空。"""

    def test_declares_four_sap_aligned_header_types(self):
        assert {'P_INVEST', 'P_CUSTOMER', 'P_INTERNAL', 'P_MAINT'} == {
            item[0] for item in PROJECT_TYPES}
        assert SEED_SCOPE_BO == 'project'
        assert SEED_LEVEL == 'header'
        for code, name, desc in PROJECT_TYPES:
            assert name and desc, code

    def test_migrate_seeds_all_types_as_active(self, tmp_path):
        db = _build_type_db(tmp_path / 'type_seed.db')
        assert seed_migrate(db) is True
        assert seed_verify(db) is True
        for code, _name, _desc in PROJECT_TYPES:
            assert _type_status(db, code) == 'active'

    def test_migrate_is_idempotent_without_overwriting_status(self, tmp_path):
        db = _build_type_db(tmp_path / 'type_seed_twice.db')
        # 实施侧先停用过一条类型，重跑迁移不得把它激活
        conn = sqlite3.connect(str(db))
        try:
            seed_row(conn, 'type_definitions', code='P_MAINT', name='维护项目',
                     scope_bo='project', level='header', status='inactive')
            conn.commit()
        finally:
            conn.close()

        assert seed_migrate(db) is True
        assert _scalar(db, 'SELECT COUNT(1) FROM type_definitions '
                           "WHERE scope_bo = 'project'") == 4
        # 实施侧停用过的类型不被重跑迁移激活
        assert _type_status(db, 'P_MAINT') == 'inactive'
        assert seed_verify(db) is False

    def test_rollback_keeps_type_referenced_by_project(self, tmp_path):
        db = _build_type_db(tmp_path / 'type_seed_rollback.db')
        assert seed_migrate(db) is True
        conn = sqlite3.connect(str(db))
        try:
            type_id = conn.execute(
                "SELECT id FROM type_definitions WHERE code = 'P_CUSTOMER'"
            ).fetchone()[0]
            seed_row(conn, 'projects', project_type_id=type_id)
            conn.commit()
        finally:
            conn.close()

        assert seed_rollback(db) is True
        assert _type_status(db, 'P_CUSTOMER') == 'active'
        for code in ('P_INVEST', 'P_INTERNAL', 'P_MAINT'):
            assert _type_status(db, code) is None
