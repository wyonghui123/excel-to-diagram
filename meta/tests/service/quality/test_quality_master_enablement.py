# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
# ALLOW_RAW_SQL: 启用冒烟用例在临时库直插草稿计划/契约行/参数值，验证服务与闸门行为。
# -*- coding: utf-8 -*-
"""T-Q3：质量主数据启用链路冒烟与权限矩阵（8 项场景，P0 不改业务执行逻辑）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.4
口径: 不改 YAML/schema；对未接线守卫只锁定现状（不写成已修复）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core import yaml_compat as yaml
from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v632__quality_master_data_alignment as v632
from meta.migrations import v635__quality_metadata_alignment as v635
from meta.services import quality_decision as decision
from meta.services import quality_gate_service as gate
from meta.services.quality_case_executors import QUALITY_ACTIONS
from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.tests import test_db_support as _tds
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    insert_inspection,
    receipt_line,
    seed_quality_fixture,
    set_batch_quality_status,
)
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, list(QUALITY_TABLES))
    seed_quality_fixture(connection)
    # 测试用物料：3=实物（另有 4=实物，item_group_id 不同）
    connection.execute(
        "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom, "
        "inspection_required) VALUES (3, 'IT-3', '实物3', 'goods', 1, 1, 1)")
    connection.execute(
        "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom, "
        "inspection_required) VALUES (4, 'IT-4', '实物4', 'goods', 2, 1, 0)")
    connection.execute(
        "INSERT INTO inspection_characteristics (id, code, name, data_type, "
        "target_value, is_required, severity, status) "
        "VALUES (3, 'CH-INACTIVE', '停用项', 'text', 'x', 1, 'major', 'inactive')")
    connection.commit()
    yield connection
    connection.close()


def _add_draft_plan(conn, plan_id, *, item_id=None, category_id=None,
                    supplier_id=None, site_id=None, priority=100,
                    lines=((1,),)) -> int:
    conn.execute(
        'INSERT INTO inspection_plans (id, plan_no, name, inspection_type, org_id, '
        'item_id, item_category_id, supplier_id, supplier_site_id, priority, '
        "version, status) VALUES (?, ?, ?, 'receiving', 1, ?, ?, ?, ?, ?, 1, 'draft')",
        (plan_id, 'QPL-202611-%06d' % plan_id, '草稿计划%d' % plan_id, item_id,
         category_id, supplier_id, site_id, priority))
    for index, row in enumerate(lines, start=1):
        char_id = row[0]
        conn.execute(
            'INSERT INTO inspection_plan_lines (plan_id, line_no, characteristic_id, '
            'is_required) VALUES (?, ?, ?, NULL)', (plan_id, index * 10, char_id))


# ── 场景 1：检验项 → 计划 → 审批 ─────────────────────────────────────
def test_scenario1_plan_approve_scope_and_transitions(conn):
    service = QualityInspectionService(conn)

    _add_draft_plan(conn, 50, item_id=3, lines=())
    with pytest.raises(QualityError) as exc:
        service.approve_plan(50)
    assert exc.value.code == 'QUALITY_PLAN_INVALID'

    _add_draft_plan(conn, 51, item_id=3, lines=((3,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(51)
    assert exc.value.code == 'QUALITY_PLAN_INVALID'

    _add_draft_plan(conn, 52, item_id=3, lines=((1,), (2,)))
    approved = service.approve_plan(52, user_id=7)
    assert approved['status'] == 'approved'
    assert approved['version'] == 1
    assert approved['approved_scope_key'] == '1|3|*|*|*|*|receiving'
    row = conn.execute(
        'SELECT status, approved_scope_key, approved_at, approved_by, version '
        'FROM inspection_plans WHERE id=52').fetchone()
    assert row[0] == 'approved'
    assert len(row[1].split('|')) == 7
    assert row[2] and row[3] == 7 and row[4] == 1

    _add_draft_plan(conn, 53, item_id=3, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(53)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_CONFLICT'

    conn.execute(
        "INSERT INTO inspections (inspection_no, inspection_type, source_doc_type, "
        "source_key, org_id, item_id, lot_qty, quality_status_before, scope_type, "
        "sample_size, status, plan_id) VALUES ('QIN-202611-900050', 'receiving', "
        "'receipt', 'receipt_line:50', 1, 3, 10, 'unrestricted', 'batch', 10, "
        "'pending', 52)")
    with pytest.raises(QualityError) as exc:
        service.obsolete_plan(52)
    assert exc.value.code == 'QUALITY_PLAN_IMMUTABLE'
    conn.execute(
        "UPDATE inspections SET status='cancelled' WHERE inspection_no='QIN-202611-900050'")
    assert service.obsolete_plan(52)['status'] == 'obsolete'

    assert service.hold_plan(1)['status'] == 'on_hold'
    resumed = service.approve_plan(1, user_id=7)
    assert resumed == {
        'status': 'approved', 'version': 2,
        'approved_scope_key': '1|1|*|*|*|*|receiving'}


# ── 场景 2：resolve_plan 优先级 / 具体度 ─────────────────────────────
def test_scenario2_resolve_plan_priority_and_specificity(conn, tmp_path):
    service = QualityInspectionService(conn)
    # 类别级（rank 8，同 priority 100）
    _add_draft_plan(conn, 60, category_id=1, lines=((1,),))
    service.approve_plan(60)
    # 供应商地点级（rank 5，同 priority 100）
    _add_draft_plan(conn, 61, item_id=1, supplier_id=7, site_id=8,
                    lines=((1,),))
    service.approve_plan(61)
    # 类别级 priority 50（优先级数值小者优先）
    _add_draft_plan(conn, 62, category_id=2, priority=50, lines=((1,),))
    service.approve_plan(62)
    # item 4 仅供应商地点级计划
    _add_draft_plan(conn, 63, item_id=4, supplier_id=7, site_id=8,
                    lines=((1,),))
    service.approve_plan(63)

    same = service.resolve_plan(org_id=1, item_id=1, item_category_id=1,
                                inspection_type='receiving')
    assert same['plan_id'] == 1
    assert same['specificity_rank'] == 7
    assert same['matched_reason'] == 'item'

    by_priority = service.resolve_plan(org_id=1, item_id=1, item_category_id=2,
                                       inspection_type='receiving')
    assert by_priority['plan_id'] == 62
    assert by_priority['specificity_rank'] == 8

    by_site = service.resolve_plan(org_id=1, item_id=1, supplier_id=7,
                                   supplier_site_id=8, inspection_type='receiving')
    assert by_site['plan_id'] == 61
    assert by_site['specificity_rank'] == 5
    assert by_site['matched_reason'] == 'item_supplier_site'

    mismatch = service.resolve_plan(org_id=1, item_id=4, supplier_id=7,
                                    supplier_site_id=9, inspection_type='receiving')
    assert mismatch is None
    assert service.resolve_plan(org_id=1, item_id=999,
                                inspection_type='receiving') is None


# ── 场景 3：无计划策略 ───────────────────────────────────────────────
def test_scenario3_no_plan_policy_block_warn_skip(conn):
    service = QualityInspectionService(conn)

    def row(line_id=11):
        return receipt_line(line_id=line_id, item_id=3, batch_id=1,
                            uom_id=1, net_qty=10, receipt_no='GR-T')

    with pytest.raises(QualityError) as exc:
        service.create_from_receipt(101, lines=[row()])
    assert exc.value.code == 'NO_INSPECTION_PLAN'

    conn.execute("UPDATE control_parameter_values SET value='skip' WHERE id=1")
    skipped = service.create_from_receipt(102, lines=[row(12)])
    assert skipped['created'] == [] and skipped['skipped'] == [12]

    conn.execute("UPDATE control_parameter_values SET value='warn' WHERE id=1")
    warned = service.create_from_receipt(103, lines=[row(13)])
    assert len(warned['created']) == 1
    inspection = conn.execute(
        'SELECT matched_reason, policy_value, plan_id, status FROM inspections '
        'WHERE id=?', (warned['created'][0],)).fetchone()
    assert inspection == ('no_plan', 'warn', None, 'pending')

    # 组织级值优先于全局值
    conn.execute(
        "INSERT INTO control_parameter_values (id, control_parameter_id, org_id, "
        "specificity_rank, value, status) VALUES (10, 1, 1, 10, 'block', 'active')")
    with pytest.raises(QualityError) as exc:
        service.create_from_receipt(104, lines=[row(14)])
    assert exc.value.code == 'NO_INSPECTION_PLAN'
    conn.execute(
        "UPDATE control_parameter_values SET value='skip' WHERE id=10")
    result = service.create_from_receipt(105, lines=[row(15)])
    assert result['skipped'] == [15]

    # 缺省 / 非法值回落 block
    conn.execute("UPDATE control_parameter_values SET value='bad' WHERE id=10")
    assert service.no_plan_policy(1) == 'block'
    conn.execute('DELETE FROM control_parameter_values')
    assert service.no_plan_policy(1) == 'block'


# ── 场景 4：触发口径（采购三值解析 + 委外现状）──────────────────────
def _make_trigger_db(tmp_path):
    path = tmp_path / 'trigger.db'
    connection = sqlite3.connect(str(path))
    create_tables(connection, list(QUALITY_TABLES))
    seed_quality_fixture(connection)
    connection.execute(
        "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom, "
        "inspection_required) VALUES (3, 'IT-3', '实物3', 'goods', 1, 1, 1)")
    connection.execute(
        "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom, "
        "inspection_required) VALUES (4, 'IT-4', '实物4', 'goods', 2, 1, 0)")
    connection.execute(
        "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom, "
        "inspection_required) VALUES (5, 'IT-5', '实物5', 'goods', 9, 1, 0)")
    connection.execute(
        "INSERT INTO control_parameter_defs (id, code, name, domain, value_type, "
        "enum_type_id, default_value, status) VALUES (2, 'quality.inspection.mode', "
        "'检验触发模式', 'inventory', 'enum', NULL, 'inherit', 'active')")
    # 基础行（不含 item_group 行；group 行稍后插入以隔离 inherit 断言）
    rows = (
        (20, None, None, None, 100, 'inherit'),
        (21, 1, None, None, 10, 'force_off'),
        (22, None, 1, None, 20, 'force_on'),
    )
    for rid, org, doc_type, group, rank, value in rows:
        connection.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'org_id, document_type_id, line_type_id, item_group_id, '
            'specificity_rank, value, status) VALUES (?, 2, ?, ?, NULL, ?, ?, ?, '
            "'active')", (rid, org, doc_type, group, rank, value))
    connection.execute(
        "INSERT INTO inspection_plans (id, plan_no, name, inspection_type, org_id, "
        "item_id, priority, version, status, approved_scope_key) VALUES (90, "
        "'QPL-202611-000090', '触发计划', 'receiving', 9, 4, 100, 1, 'approved', "
        "'9|4|*|*|*|*|receiving')")
    connection.execute(
        "INSERT INTO inspection_plan_lines (id, plan_id, line_no, characteristic_id, "
        "is_required) VALUES (90, 90, 10, 1, NULL)")
    connection.commit()
    return connection, str(path)


def test_scenario4_receipt_trigger_mode_resolution(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），PG 不可用')
    from meta.core.datasource import get_data_source
    from meta.services.receipt.access_mixin import ReceiptAccessMixin
    from meta.services.receipt.quality_mixin import ReceiptQualityMixin

    class _Probe(ReceiptQualityMixin, ReceiptAccessMixin):
        def __init__(self, ds):
            self._ds = ds
            self._line_items = None

    connection, path = _make_trigger_db(tmp_path)
    try:
        ds = get_data_source('sqlite', database=path)
        probe = _Probe(ds)

        def resolve(item_id, org=1, doc=1):
            return probe._resolve_inspection_required(
                item_id, {'inventory_org_id': org, 'document_type_id': doc})

        # inherit：读 items.inspection_required
        connection.execute(
            'UPDATE items SET inspection_required=1 WHERE id=4')
        connection.commit()
        assert resolve(4, org=9, doc=9) is True
        # 端到端：采购收货建检（org9/item4 命中已批准计划）
        created = QualityInspectionService(connection).create_from_receipt(
            501, lines=[receipt_line(line_id=21, item_id=4, batch_id=1,
                                     org_id=9, uom_id=1, net_qty=5)])
        assert len(created['created']) == 1
        connection.execute(
            'UPDATE items SET inspection_required=0 WHERE id=4')
        connection.commit()
        assert resolve(4, org=9, doc=9) is False
        # org 级 force_off 覆盖物料开关=1
        connection.execute(
            'UPDATE items SET inspection_required=1 WHERE id=4')
        connection.commit()
        assert resolve(4, org=1, doc=1) is False
        # doc 级 force_on（org=2 无匹配）覆盖物料开关=0
        connection.execute(
            'UPDATE items SET inspection_required=0 WHERE id=4')
        connection.commit()
        assert resolve(4, org=2, doc=1) is True
        # item_group 级：group1 force_off 覆盖物料 1；group2 force_on 覆盖物料 0
        connection.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'org_id, document_type_id, line_type_id, item_group_id, '
            "specificity_rank, value, status) VALUES (23, 2, NULL, NULL, NULL, "
            "1, 30, 'force_off', 'active')")
        connection.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'org_id, document_type_id, line_type_id, item_group_id, '
            "specificity_rank, value, status) VALUES (24, 2, NULL, NULL, NULL, "
            "2, 30, 'force_on', 'active')")
        connection.commit()
        assert resolve(3, org=2, doc=2) is False
        assert resolve(4, org=2, doc=2) is True
        # 缺省回落 inherit（item5 group9 无 group 行）
        assert resolve(5, org=7, doc=7) is False

        # 服务不读取 item_attribute_values（静态 + 行为）
        source = open(os.path.join(
            REPO_ROOT, 'meta', 'services', 'receipt', 'quality_mixin.py'),
            encoding='utf-8').read()
        assert 'item_attribute_values' not in source
        connection.execute(
            'CREATE TABLE IF NOT EXISTS item_attribute_values ('
            'id INTEGER PRIMARY KEY, item_id INTEGER, attribute_code TEXT, value TEXT)')
        connection.execute(
            "INSERT INTO item_attribute_values (item_id, attribute_code, value) "
            "VALUES (5, 'inspection_required', '1')")
        connection.commit()
        assert resolve(5, org=7, doc=7) is False
    finally:
        connection.close()

    # T-Q10（SS-Q03 收敛）：委外收货接入同一三值解析器，不再直读 items.inspection_required
    subcontract = open(os.path.join(
        REPO_ROOT, 'meta', 'services', 'subcontract_service.py'),
        encoding='utf-8').read()
    start = subcontract.index('    def _create_receipt_inspection(')
    end = subcontract.index('    def apply_quality_decision(', start)
    region = subcontract[start:end]
    assert 'resolve_inspection_required' in region
    assert "item.get('inspection_required')" not in region
    assert 'quality.inspection.mode' not in region

    service_source = open(os.path.join(
        REPO_ROOT, 'meta', 'services', 'quality_inspection_service.py'),
        encoding='utf-8').read()
    assert 'item_attribute_values' not in service_source


# ── 场景 5：质量闸门与 override_release ──────────────────────────────
def test_scenario5_quality_gate_and_override_release(conn):
    service = QualityInspectionService(conn)
    set_batch_quality_status(conn, 'blocked')
    for action in ('issue', 'ship'):
        with pytest.raises(QualityError) as exc:
            gate.assert_quality_releasable(conn, action=action, batch_id=1)
        assert exc.value.code == 'QUALITY_HOLD'

    created = service.create_manual({
        'org_id': 1, 'item_id': 1, 'batch_id': 1, 'uom_id': 1,
        'lot_qty': 10, 'inspection_date': '2026-11-22'})
    inspection_id = created['inspection_id']
    service.start(inspection_id)
    lines = service._lines(inspection_id)
    service.save_results(inspection_id, [
        {'id': lines[0]['id'], 'result_value': '3', 'result_state': 'fail'}])
    service.complete(inspection_id, 'use_as_is', note='让步放行处理')
    assert conn.execute(
        'SELECT quality_status FROM batches WHERE id=1').fetchone()[0] == 'unrestricted'
    gate.assert_quality_releasable(conn, action='issue', batch_id=1)

    set_batch_quality_status(conn, 'blocked')
    from meta.core.permission_gate import evaluate_code
    editor_info = {'id': 2, 'permissions': ['quality_inspection:read']}
    admin_info = {'id': 1, 'permissions': ['*']}
    assert evaluate_code(editor_info, 'quality_inspection:override_release') is False
    assert evaluate_code(admin_info, 'quality_inspection:override_release') is True
    with pytest.raises(QualityError) as exc:
        gate.assert_status_transfer_allowed(
            conn, 'blocked', 'unrestricted', reason='MRB 让步放行',
            batch_id=1, has_override=False)
    assert exc.value.code == 'QUALITY_OVERRIDE_FORBIDDEN'
    evidence = gate.assert_status_transfer_allowed(
        conn, 'blocked', 'unrestricted', reason='MRB 让步放行',
        user_id=1, batch_id=1, has_override=True)
    assert evidence == 'override'


# ── 场景 6：权限矩阵（v632 后临时 DB）───────────────────────────────
_PERM_TABLES = (
    'permissions', 'permission_sets', 'permission_set_permissions', 'menus',
    'case_types', 'number_sequences', 'enum_types', 'enum_values',
    'type_definitions', 'control_parameter_defs', 'control_parameter_values',
)


def _make_perm_db(tmp_path):
    path = tmp_path / 'perm.db'
    connection = sqlite3.connect(str(path))
    create_tables(connection, list(_PERM_TABLES))
    connection.execute(
        'INSERT INTO permission_sets (id, code, name, is_active, is_system) '
        "VALUES (1, 'admin', '系统管理员', 1, 1), "
        "(2, 'editor', '编辑者', 1, 1), (3, 'viewer', '查看者', 1, 1)")
    connection.execute(
        "INSERT INTO permissions (id, code, name) VALUES (900, '*', '全部权限')")
    connection.execute(
        'INSERT INTO permission_set_permissions (permission_set_id, permission_id, '
        'granted) VALUES (1, 900, 1)')
    connection.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
        "parent_menu, sort_order, is_active, show_in_sidebar, auto_generated) "
        "VALUES ('quality-management', '质量管理', '', 'custom_page', '', 100, 1, "
        "1, 0)")
    connection.execute(
        "INSERT INTO number_sequences (id, code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES (25, 'CASE_NO', '议题编号', "
        "'CASE-{DATE:yyyymm}-{SEQ:4}', 'created_at', 1, 'error', 'active')")
    connection.commit()
    connection.close()
    assert v344.migrate(str(path)) is True
    assert v632.migrate(str(path)) is True
    assert v635.migrate(str(path)) is True
    return path


def test_scenario6_permission_matrix_after_v635(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），PG 不可用')
    from meta.core.permission_gate import evaluate_code
    path = _make_perm_db(tmp_path)
    connection = sqlite3.connect(str(path))
    try:
        def grants(name):
            rows = connection.execute(
                'SELECT p.code FROM permission_set_permissions psp '
                'JOIN permission_sets ps ON ps.id=psp.permission_set_id '
                'JOIN permissions p ON p.id=psp.permission_id '
                'WHERE ps.name=? AND psp.granted=1', (name,)).fetchall()
            return {row[0] for row in rows}

        viewer = grants('查看者')
        editor = grants('编辑者')
        admin = grants('系统管理员')
        assert viewer == {
            'quality_inspection:read', 'quality_characteristic:read',
            'quality_plan:read'}
        assert editor == {
            'quality_inspection:read', 'quality_inspection:create',
            'quality_inspection:record', 'quality_inspection:complete',
            'quality_inspection:cancel', 'quality_characteristic:read',
            'quality_characteristic:manage', 'quality_plan:read',
            'quality_plan:manage', 'quality_plan:approve'}
        assert not {code for code in editor | viewer
                    if code.startswith('inspection')}
        menus = connection.execute(
            'SELECT menu_code, required_permissions FROM menus '
            'WHERE menu_code IN (?, ?, ?)',
            ('quality-characteristics', 'quality-inspection-plans',
             'quality-inspections')).fetchall()
        assert len(menus) == 3
        for _code, raw in menus:
            required = set(json.loads(raw))
            # T-Q5d：查看者可见 3 菜单（菜单仅要求 read 码）；创建/维护仍受 manage/create 控制
            assert required <= viewer, required - viewer
            assert all(code.startswith('quality_') for code in required)

        assert evaluate_code({'permissions': sorted(editor)},
                             'quality_inspection:override_release') is False
        assert evaluate_code({'permissions': sorted(admin)},
                             'quality_inspection:override_release') is True
    finally:
        connection.close()


# ── 场景 7：单一事实静态断言 ─────────────────────────────────────────
def test_scenario7_single_source_static_assertions():
    service_files = (
        'meta/services/quality_inspection_service.py',
        'meta/services/quality_gate_service.py',
        'meta/services/quality_decision.py',
        'meta/services/quality_rollup.py',
        'meta/services/quality_case_executors.py',
        'meta/services/receipt/quality_mixin.py',
    )
    for rel in service_files:
        text = open(os.path.join(REPO_ROOT, rel), encoding='utf-8').read()
        assert 'inventory_balances' not in text, rel
        assert 'inventory_transactions' not in text, rel
        assert 'batch_tracked' not in text, rel
        assert 'serial_tracked' not in text, rel
        assert not re.search(
            r'(?is)\b(?:insert\s+into|update|delete\s+from)\s+items\b', text), rel
        for match in re.finditer(
                r'(?is)UPDATE\s+(batches|serial_numbers)\s+SET\s+([^;\'"]+)', text):
            assignments = [part.split('=')[0].strip()
                           for part in match.group(2).split(',')]
            assert assignments == ['quality_status'], (rel, assignments)

    service = open(os.path.join(
        REPO_ROOT, 'meta', 'services', 'quality_inspection_service.py'),
        encoding='utf-8').read()
    start = service.index('    def approve_plan(')
    end = service.index('    def hold_plan(')
    for match in re.finditer(
            r"'approved_scope_key'\s*:\s*([^,}\n]+)", service):
        value = match.group(1).strip()
        if value == 'None':
            continue
        assert start <= match.start() < end, value

    fixture = open(os.path.join(
        REPO_ROOT, 'meta', 'tests', 'shared', 'quality_fixtures.py'),
        encoding='utf-8').read()
    fn_start = fixture.index('def enable_item_inspection(')
    fn_end = fixture.index('\ndef ', fn_start + 1)
    block = fixture[fn_start:fn_end]
    assert 'build_plan_scope_key' in block
    assert "'approved'" in block
    assert "'approved', NULL" not in block
    assert "100, 1, 'approved', NULL" not in block
    assert "'1|1|*|*|*|receiving'" not in fixture
    assert "'1|1|*|*|*|*|receiving'" in fixture


# ── 场景 8：SS 一致性锁定 ────────────────────────────────────────────
def test_scenario8_ss_consistency_locks(conn):
    yaml_data = yaml.safe_load(open(
        os.path.join(SCHEMA_DIR, 'inspection.yaml'), encoding='utf-8').read())
    disposition_field = [f for f in yaml_data['fields']
                         if f.get('id') == 'disposition'][0]
    enum_dispositions = tuple(e['value'] for e in disposition_field['enum_values'])
    assert decision.DISPOSITIONS == enum_dispositions
    assert len(enum_dispositions) == 6

    action_codes = {row[0] for row in QUALITY_ACTIONS}
    assert set(decision.FAIL_DISPOSITIONS) == action_codes
    assert action_codes == set(v344.CASE_TYPE['allowed_action_codes'])
    assert len(action_codes) == 5 and 'accept' not in action_codes

    # 拒收议题 severity 恒 major（不消费检验项 severity）
    class _CaseStub:
        payload = None

        def open_case(self, payload, actor='', commit=False):
            self.payload = dict(payload)
            return {'id': 1}

    stub = _CaseStub()
    service = QualityInspectionService(conn)
    service._open_quality_case(
        1, {'inspection_no': 'QIN-202611-900077'}, '拒收', 7,
        '2026-11-22 10:00:00', stub)
    assert stub.payload['severity'] == 'major'
    assert v344.CASE_TYPE['default_severity'] == 'major'

    # _next_no 对齐 QPL/QIN pattern（PREFIX-YYYYMM-######）
    qpl = QualityInspectionService._next_no(
        conn, 'inspection_plans', 'plan_no', 'QPL', '2026-12-20')
    assert re.match(r'^QPL-\d{6}-\d{6}$', qpl)
    assert qpl == 'QPL-202612-000001'
    # T-Q5f：走 NumberSequenceEngine 后按周期月复位、同月单调递增
    assert QualityInspectionService._next_no(
        conn, 'inspection_plans', 'plan_no', 'QPL', '2026-12-20'
    ) == 'QPL-202612-000002'
    assert QualityInspectionService._next_no(
        conn, 'inspection_plans', 'plan_no', 'QPL', '2026-11-05'
    ) == 'QPL-202611-000001'
    assert QualityInspectionService._next_no(
        conn, 'inspection_plans', 'plan_no', 'QPL', '2026-11-05'
    ) == 'QPL-202611-000002'
    qin = QualityInspectionService._next_no(
        conn, 'inspections', 'inspection_no', 'QIN', '2026-12-20')
    assert re.match(r'^QIN-\d{6}-\d{6}$', qin)
    for prefix, _name, pattern, _date_field in v344.NUMBER_SEQUENCES:
        if prefix not in ('QPL', 'QIN'):
            continue
        regex = (pattern.replace('{DATE:yyyymm}', r'\d{6}')
                 .replace('{SEQ:6}', r'\d{6}'))
        sample = qpl if prefix == 'QPL' else qin
        assert re.match('^%s$' % regex, sample), (prefix, pattern, sample)

    # no_plan_policy 兜底 block / 值域
    conn.execute(
        "UPDATE control_parameter_values SET value='weird' WHERE id=1")
    assert service.no_plan_policy(1) == 'block'
    conn.execute('DELETE FROM control_parameter_values')
    assert service.no_plan_policy(1) == 'block'

    # 批准后 approved_scope_key 7 段且与 build_plan_scope_key 一致
    _add_draft_plan(conn, 80, item_id=3, lines=((1,),))
    result = service.approve_plan(80)
    plan = conn.execute(
        'SELECT org_id, item_id, item_category_id, supplier_id, supplier_site_id, '
        'inspection_type, approved_scope_key FROM inspection_plans WHERE id=80'
    ).fetchone()
    expected = QualityInspectionService.build_plan_scope_key({
        'org_id': plan[0], 'item_id': plan[1], 'item_category_id': plan[2],
        'supplier_id': plan[3], 'supplier_site_id': plan[4],
        'inspection_type': plan[5]})
    assert len(plan[6].split('|')) == 7
    assert plan[6] == expected == result['approved_scope_key']


class _GuardDS:
    """守卫校验用极简 data_source（满足 query + execute）。"""

    dialect = 'sqlite'

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def test_scenario9_plan_scope_validation_and_guard(conn):
    """T-Q5a：适用范围校验（类别/供应商地点/锚点），服务与 BO 守卫同一实现。"""
    from meta.core.guard_registry import GuardContext
    from meta.core.guard_registry import inspection_plan_scope_valid as guard

    conn.executescript("""
        CREATE TABLE item_groups (
            id INTEGER PRIMARY KEY, tenant_id INTEGER DEFAULT 1,
            code TEXT, name TEXT);
        CREATE TABLE locations (
            id INTEGER PRIMARY KEY, tenant_id INTEGER DEFAULT 1,
            code TEXT, name TEXT, location_type TEXT, party_id INTEGER);
        INSERT INTO item_groups (id, code, name) VALUES (1, 'G1', '组1');
        INSERT INTO locations (id, code, name, location_type, party_id) VALUES
            (10, 'L10', '供应商地点', 'supplier_site', 5),
            (11, 'L11', '仓库', 'warehouse', 5),
            (12, 'L12', '他供应商地点', 'supplier_site', 6);
    """)
    conn.commit()
    service = QualityInspectionService(conn)

    # 非法样例 1：物料类别不存在
    _add_draft_plan(conn, 91, category_id=999, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(91)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_INVALID'
    assert exc.value.field == 'item_category_id'

    # 非法样例 2：有地点无供应商
    _add_draft_plan(conn, 92, item_id=3, supplier_id=None, site_id=10, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(92)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_INVALID'
    assert exc.value.field == 'supplier_id'

    # 非法样例 3：地点不存在
    _add_draft_plan(conn, 93, item_id=3, supplier_id=5, site_id=999, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(93)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_INVALID'
    assert exc.value.field == 'supplier_site_id'

    # 非法样例 4：地点类型非 supplier_site
    _add_draft_plan(conn, 94, item_id=3, supplier_id=5, site_id=11, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(94)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_INVALID'
    assert exc.value.field == 'supplier_site_id'

    # 非法样例 5：地点不属于该供应商
    _add_draft_plan(conn, 95, item_id=3, supplier_id=5, site_id=12, lines=((1,),))
    with pytest.raises(QualityError) as exc:
        service.approve_plan(95)
    assert exc.value.code == 'QUALITY_PLAN_SCOPE_INVALID'
    assert exc.value.field == 'supplier_site_id'

    # 合法样例 1：类别级（类别存在）
    _add_draft_plan(conn, 96, category_id=1, lines=((1,),))
    assert service.approve_plan(96)['status'] == 'approved'

    # 合法样例 2：物料 + 供应商地点级（地点存在且属于该供应商）
    _add_draft_plan(conn, 97, item_id=3, supplier_id=5, site_id=10, lines=((1,),))
    approved = service.approve_plan(97)
    assert approved['status'] == 'approved'
    assert approved['approved_scope_key'] == '1|3|*|5|10|*|receiving'

    # BO 守卫：create 缺锚点 / 类别不存在 / 合法
    ds = _GuardDS(conn)

    def _ctx(action, params, old_data=None):
        return GuardContext(object_id='inspection_plan', action=action,
                            params=params, old_data=old_data or {},
                            data_source=ds,
                            meta_object=None)

    no_anchor = guard(_ctx('crud_create', {'org_id': 1, 'name': '无锚点'}))
    assert not no_anchor.ok and no_anchor.rule == 'QUALITY_PLAN_SCOPE_INVALID'
    bad_cat = guard(_ctx('crud_create', {'org_id': 1, 'item_category_id': 999}))
    assert not bad_cat.ok and bad_cat.field_name == 'item_category_id'
    good = guard(_ctx('crud_create', {
        'org_id': 1, 'item_category_id': 1, 'supplier_id': 5, 'supplier_site_id': 10}))
    assert good.ok
    # update：合并旧行后地点与供应商不一致被拒
    bad_update = guard(_ctx('crud_update', {'supplier_site_id': 12},
                            old_data={'org_id': 1, 'item_id': 3, 'supplier_id': 5}))
    assert not bad_update.ok and bad_update.field_name == 'supplier_site_id'
    ok_update = guard(_ctx('crud_update', {'supplier_site_id': 10},
                           old_data={'org_id': 1, 'item_id': 3, 'supplier_id': 5}))
    assert ok_update.ok


def test_scenario10_characteristic_validation_and_line_guards(conn):
    """T-Q5c：检验项规格校验 + 计划行/检验行父状态只读守卫。"""
    from meta.core.guard_registry import GuardContext
    from meta.core.guard_registry import (
        inspection_characteristic_spec_valid as char_guard,
    )
    from meta.core.guard_registry import (
        inspection_line_parent_editable as insp_line_guard,
    )
    from meta.core.guard_registry import (
        inspection_plan_line_parent_draft as plan_line_guard,
    )

    ds = _GuardDS(conn)

    def _ctx(object_id, action, params, old_data=None):
        return GuardContext(object_id=object_id, action=action, params=params,
                            old_data=old_data or {}, data_source=ds,
                            meta_object=None)

    invalid = [
        ({'data_type': 'numeric', 'uom_id': None, 'target_value': '10',
          'lower_limit': 1, 'upper_limit': 20}, 'uom_id'),
        ({'data_type': 'numeric', 'uom_id': 1, 'target_value': '10',
          'lower_limit': 20, 'upper_limit': 5}, 'lower_limit'),
        ({'data_type': 'numeric', 'uom_id': 1, 'target_value': '30',
          'lower_limit': 1, 'upper_limit': 20}, 'target_value'),
        ({'data_type': 'numeric', 'uom_id': 1, 'target_value': 'abc',
          'lower_limit': 1, 'upper_limit': 20}, 'target_value'),
        ({'data_type': 'text', 'target_value': 'ok', 'lower_limit': 1},
         'lower_limit'),
        ({'data_type': 'boolean', 'target_value': 'maybe'}, 'target_value'),
        ({'data_type': 'date', 'target_value': '2026/01/01'}, 'target_value'),
        ({'data_type': 'date', 'target_value': '2026-02-30'}, 'target_value'),
        ({'data_type': 'text', 'target_value': 'ok', 'precision': 7},
         'precision'),
    ]
    for payload, field in invalid:
        result = char_guard(_ctx('inspection_characteristic', 'crud_create', payload))
        assert not result.ok, payload
        assert result.field_name == field, (payload, result.field_name)
        assert result.rule == 'QUALITY_CHARACTERISTIC_SPEC_INVALID'

    valid = [
        {'data_type': 'numeric', 'uom_id': 1, 'target_value': '10',
         'lower_limit': 1, 'upper_limit': 20, 'precision': 2},
        {'data_type': 'text', 'target_value': '完好'},
        {'data_type': 'boolean', 'target_value': '是'},
        {'data_type': 'date', 'target_value': '2026-01-01'},
    ]
    for payload in valid:
        result = char_guard(_ctx('inspection_characteristic', 'crud_create', payload))
        assert result.ok, (payload, result.message)

    updated = char_guard(_ctx(
        'inspection_characteristic', 'crud_update', {'target_value': '50'},
        old_data={'data_type': 'numeric', 'uom_id': 1, 'target_value': '10',
                  'lower_limit': 1, 'upper_limit': 20}))
    assert not updated.ok and updated.field_name == 'target_value'

    # 计划行：draft 允许，approved 拒绝（含 update/delete）
    _add_draft_plan(conn, 100, item_id=3, lines=((1,),))
    assert plan_line_guard(_ctx(
        'inspection_plan_line', 'crud_create', {'plan_id': 100})).ok
    conn.execute("UPDATE inspection_plans SET status='approved' WHERE id=100")
    denied = plan_line_guard(_ctx(
        'inspection_plan_line', 'crud_create', {'plan_id': 100}))
    assert not denied.ok and denied.rule == 'QUALITY_PLAN_IMMUTABLE'
    denied_update = plan_line_guard(_ctx(
        'inspection_plan_line', 'crud_update', {'note': 'x'},
        old_data={'plan_id': 100}))
    assert not denied_update.ok and denied_update.rule == 'QUALITY_PLAN_IMMUTABLE'
    denied_delete = plan_line_guard(_ctx(
        'inspection_plan_line', 'crud_delete', {}, old_data={'plan_id': 100}))
    assert not denied_delete.ok and denied_delete.rule == 'QUALITY_PLAN_IMMUTABLE'

    # 检验行：pending/in_progress 允许，终态拒绝
    open_ids = [
        insert_inspection(conn, inspection_no='QIN-202611-990001', status='pending'),
        insert_inspection(conn, inspection_no='QIN-202611-990002', status='in_progress'),
    ]
    closed_ids = [
        insert_inspection(conn, inspection_no='QIN-202611-990003', status='accepted'),
        insert_inspection(conn, inspection_no='QIN-202611-990004', status='rejected'),
        insert_inspection(conn, inspection_no='QIN-202611-990005', status='cancelled'),
    ]
    for inspection_id in open_ids:
        assert insp_line_guard(_ctx(
            'inspection_line', 'crud_create', {'inspection_id': inspection_id})).ok
    for inspection_id in closed_ids:
        result = insp_line_guard(_ctx(
            'inspection_line', 'crud_create', {'inspection_id': inspection_id}))
        assert not result.ok and result.rule == 'QUALITY_STATE_INVALID'
    deleted = insp_line_guard(_ctx(
        'inspection_line', 'crud_delete', {}, old_data={'inspection_id': closed_ids[0]}))
    assert not deleted.ok and deleted.rule == 'QUALITY_STATE_INVALID'


def test_scenario11_number_engine_concurrency_and_exhaust(tmp_path):
    """T-Q5f：编号引擎并发唯一 / 月复位 / on_exhaust=error 抛错。"""
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），PG 不可用')
    import threading

    from meta.core.number_sequence_engine import NumberSequenceError
    from meta.tests.shared.schema_subset import create_tables

    db_path = tmp_path / 'number_engine.db'
    setup = sqlite3.connect(str(db_path), timeout=30)
    create_tables(setup, ['number_sequences'])
    setup.execute(
        "INSERT INTO number_sequences (id, code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES (1, 'QPL', '计划编号', "
        "'QPL-{DATE:yyyymm}-{SEQ:6}', 'created_at', 1, 'error', 'active')")
    setup.commit()
    setup.close()

    results = []
    errors = []
    lock = threading.Lock()

    def worker():
        local = sqlite3.connect(str(db_path), timeout=30)
        try:
            for _ in range(5):
                value = QualityInspectionService._next_no(
                    local, 'inspection_plans', 'plan_no', 'QPL', '2026-12-20')
                with lock:
                    results.append(value)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)
        finally:
            local.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    assert len(results) == 40
    assert len(set(results)) == 40
    suffixes = sorted(int(item.rsplit('-', 1)[-1]) for item in results)
    assert suffixes == list(range(1, 41))
    assert all(re.match(r'^QPL-202612-\d{6}$', item) for item in results)

    # on_exhaust=error：流水超出位数必须抛错（不静默回落表扫描）
    setup = sqlite3.connect(str(db_path), timeout=30)
    setup.execute(
        "UPDATE number_sequences SET pattern='QPL-{DATE:yyyymm}-{SEQ:2}', "
        "start_value=99 WHERE code='QPL'")
    setup.commit()
    setup.close()
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        assert QualityInspectionService._next_no(
            conn, 'inspection_plans', 'plan_no', 'QPL', '2027-01-15'
        ) == 'QPL-202701-99'
        with pytest.raises(NumberSequenceError):
            QualityInspectionService._next_no(
                conn, 'inspection_plans', 'plan_no', 'QPL', '2027-01-15')
    finally:
        conn.close()


def test_scenario11b_no_plan_policy_registry_sources(conn, caplog):
    """T-Q5f：no_plan_policy 值域/默认读枚举与控制参数 def；非法值回落 block 并告警。"""
    conn.executescript("""
        CREATE TABLE enum_values (
            id INTEGER PRIMARY KEY, enum_type_id TEXT, code TEXT,
            name TEXT, sort_order INTEGER, is_active INTEGER DEFAULT 1);
        INSERT INTO enum_values (enum_type_id, code, sort_order, is_active)
        VALUES ('quality_no_plan_policy', 'block', 1, 1),
               ('quality_no_plan_policy', 'warn', 2, 1),
               ('quality_no_plan_policy', 'skip', 3, 1);
    """)
    conn.execute(
        "UPDATE control_parameter_defs SET default_value='warn' WHERE id=1")
    conn.execute('DELETE FROM control_parameter_values')
    conn.commit()
    service = QualityInspectionService(conn)
    assert service.no_plan_policy(1) == 'warn'

    conn.execute(
        "INSERT INTO control_parameter_values "
        "(id, control_parameter_id, org_id, specificity_rank, value, status) "
        "VALUES (1, 1, NULL, 100, 'skip', 'active')")
    conn.commit()
    assert service.no_plan_policy(1) == 'skip'

    conn.execute(
        "UPDATE control_parameter_values SET value='illegal' WHERE id=1")
    conn.commit()
    with caplog.at_level('WARNING'):
        assert service.no_plan_policy(1) == 'block'
    assert any('非法 no_plan_policy' in record.message for record in caplog.records)


def test_scenario13_case_severity_wiring_and_v636_enum_binding(conn, tmp_path):
    """T-Q6：议题严重度取检验行最高严重度/回落 case_types 默认；UD 枚举迁移绑定。"""
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），PG 不可用')
    service = QualityInspectionService(conn)
    inspection_id = insert_inspection(
        conn, inspection_no='QIN-202611-990101', status='rejected')
    conn.executemany(
        'INSERT INTO inspection_lines (inspection_id, line_no, sample_no, '
        'characteristic_id, characteristic_code, characteristic_name, '
        'data_type, severity, is_required) '
        "VALUES (?, ?, 1, 1, 'CH-SEV', '尺寸', 'numeric', ?, 1)",
        [(inspection_id, 10, 'minor'), (inspection_id, 20, 'critical')])
    conn.commit()

    class _StubCaseService:
        def __init__(self):
            self.payload = None

        def open_case(self, payload, actor=None, commit=False):
            self.payload = dict(payload)
            return {'id': 7}

    stub = _StubCaseService()
    case_id = service._open_quality_case(
        inspection_id, {'inspection_no': 'QIN-202611-990101'},
        '判定拒收', 1, '2026-12-20 00:00:00', stub)
    assert case_id == 7
    assert stub.payload['severity'] == 'critical'
    assert stub.payload['case_type_code'] == 'QUALITY'

    # 无检验行 → 回落 case_types(QUALITY).default_severity
    conn.executescript("""
        CREATE TABLE case_types (
            id INTEGER PRIMARY KEY, code TEXT, default_severity TEXT);
        INSERT INTO case_types (code, default_severity) VALUES ('QUALITY', 'minor');
    """)
    conn.execute('DELETE FROM inspection_lines WHERE inspection_id=?',
                 (inspection_id,))
    conn.commit()
    assert service._case_severity(inspection_id) == 'minor'

    # v636 迁移：UD 原因/缺陷枚举种子 + case_types(QUALITY) 绑定
    from meta.migrations import v636__quality_case_enum_binding as v636
    path = tmp_path / 'v636.db'
    edge = sqlite3.connect(str(path))
    edge.executescript("""
        CREATE TABLE enum_types (
            id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
            dimension_schema TEXT, description TEXT, created_at TEXT);
        CREATE TABLE enum_values (
            id INTEGER PRIMARY KEY, enum_type_id TEXT, code TEXT, name TEXT,
            name_en TEXT, sort_order INTEGER, is_active INTEGER,
            is_system INTEGER, created_at TEXT);
        CREATE TABLE case_types (
            id INTEGER PRIMARY KEY, code TEXT, reason_enum_type_id TEXT,
            defect_enum_type_id TEXT);
        INSERT INTO case_types (id, code) VALUES (1, 'QUALITY');
    """)
    edge.commit()
    edge.close()
    assert v636.migrate(str(path)) is True
    assert v636.verify(str(path)) is True
    assert v636.migrate(str(path)) is True
    assert v636.verify(str(path)) is True
    edge = sqlite3.connect(str(path))
    try:
        row = edge.execute(
            "SELECT reason_enum_type_id, defect_enum_type_id FROM case_types "
            "WHERE code='QUALITY'").fetchone()
        assert row == ('quality_nonconformance_reason', 'quality_defect_code')
        codes = {r[0] for r in edge.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='quality_defect_code'")}
        assert {'appearance', 'dimension', 'performance'} <= codes
    finally:
        edge.close()
    assert v636.rollback(str(path)) is True
    edge = sqlite3.connect(str(path))
    try:
        row = edge.execute(
            "SELECT reason_enum_type_id, defect_enum_type_id FROM case_types "
            "WHERE code='QUALITY'").fetchone()
        assert row == (None, None)
        assert edge.execute(
            "SELECT COUNT(*) FROM enum_types WHERE id IN "
            "('quality_nonconformance_reason','quality_defect_code')").fetchone()[0] == 0
    finally:
        edge.close()
