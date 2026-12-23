# ALLOW_RAW_SQL: 架构测试在临时库自建最小质量元数据表并播种旧权限/菜单，验证 v632 数据对齐。
# -*- coding: utf-8 -*-
"""T-Q1：质量权限 / 菜单单源对齐（v344 + v632 临时库 + 静态字面量断言）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.2 / §5 #1~#4
口径: 只读验证迁移数据行，不改 DDL / YAML。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v632__quality_master_data_alignment as v632
from meta.migrations import v635__quality_metadata_alignment as v635
from meta.migrations import v641__quality_supplier_qualification_gate as v641
from meta.migrations import v644__quality_calibration_permissions as v644
from meta.migrations import v648__quality_sampling_plan_permissions as v648
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')

TABLES = (
    'permissions', 'permission_sets', 'permission_set_permissions', 'menus',
    'case_types', 'number_sequences', 'enum_types', 'enum_values',
    'type_definitions', 'control_parameter_defs', 'control_parameter_values',
)

QUALITY_PERMISSIONS = {
    'quality_characteristic:read', 'quality_characteristic:manage',
    'quality_plan:read', 'quality_plan:manage', 'quality_plan:approve',
    'quality_plan:override_supplier_qualification',
    'quality_inspection:read', 'quality_inspection:create',
    'quality_inspection:record', 'quality_inspection:complete',
    'quality_inspection:cancel', 'quality_inspection:override_release',
    # P2-4a（v644）：设备校准显式权限（4 码）
    'quality_calibration:read', 'quality_calibration:manage',
    'quality_calibration_spec:read', 'quality_calibration_spec:manage',
    # P2-5（v648）：AQL 抽样方案显式权限（2 码）
    'quality_sampling_plan:read', 'quality_sampling_plan:manage',
}

#: v635 后默认权限集（read 权限码细分：查看者仅 read，manage 仅编辑者）
VIEWER_GRANTS = {
    'quality_inspection:read', 'quality_characteristic:read',
    'quality_plan:read',
    # P2-4a（v644）：查看者 +2 read
    'quality_calibration:read', 'quality_calibration_spec:read',
    # P2-5（v648）：查看者 +1 read
    'quality_sampling_plan:read',
}
EDITOR_GRANTS = VIEWER_GRANTS | {
    'quality_characteristic:manage', 'quality_plan:manage',
    'quality_plan:approve',
    # P2-2（v641）：默认仅授予持有 quality_plan:approve 的权限集（编辑者）
    'quality_plan:override_supplier_qualification',
    # P2-4a（v644）：编辑者 +2 manage
    'quality_calibration:manage', 'quality_calibration_spec:manage',
    # P2-5（v648）：编辑者 +1 manage
    'quality_sampling_plan:manage',
    'quality_inspection:create', 'quality_inspection:record',
    'quality_inspection:complete', 'quality_inspection:cancel',
}
MENU_REQUIRED = {
    'quality-characteristics': ['quality_characteristic:read'],
    'quality-inspection-plans': ['quality_plan:read'],
    'quality-inspections': ['quality_inspection:read'],
    'quality-equipment-calibrations': ['quality_calibration:read'],
    'quality-equipment-calibration-specs': ['quality_calibration_spec:read'],
    'quality-aql-sampling-plans': ['quality_sampling_plan:read'],
}

OLD_MENU_CODES = (
    'inspection-management', 'inspection-plan-management',
    'inspection-characteristic-management',
)
NEW_MENU_CODES = (
    'quality-characteristics', 'quality-inspection-plans', 'quality-inspections',
    'quality-equipment-calibrations', 'quality-equipment-calibration-specs',
    'quality-aql-sampling-plans',
)

_OLD_PERMS = tuple(
    '%s:%s' % (prefix, action)
    for prefix in ('inspection', 'inspection_line', 'inspection_plan',
                   'inspection_plan_line', 'inspection_characteristic')
    for action in ('create', 'read', 'update', 'delete')
)


def _seed_legacy(conn):
    conn.execute(
        'INSERT INTO permission_sets (id, code, name, is_active, is_system) '
        "VALUES (1, 'admin', '系统管理员', 1, 1), "
        "(2, 'editor', '编辑者', 1, 1), (3, 'viewer', '查看者', 1, 1)")
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
        "object_types, primary_object_type, bo_bindings, required_permissions, "
        "parent_menu, sort_order, is_active, show_in_sidebar, auto_generated) "
        "VALUES ('quality-management', '质量管理', '', 'custom_page', '[]', '', "
        "'[]', '[]', '', 100, 1, 1, 0)")
    for code in OLD_MENU_CODES:
        conn.execute(
            'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
            'object_types, primary_object_type, bo_bindings, required_permissions, '
            'parent_menu, sort_order, is_active, show_in_sidebar, auto_generated) '
            "VALUES (?, ?, '/quality/legacy', 'object_list', '[]', '', '[]', "
            "'[\"inspection:read\"]', 'quality-management', 110, 1, 0, 0)",
            (code, code))
    for code in _OLD_PERMS:
        conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                     (code, code))
    old_ids = {row[0]: row[1] for row in conn.execute(
        'SELECT code, id FROM permissions').fetchall()}
    for set_id in (2, 3):
        for code in _OLD_PERMS:
            conn.execute(
                'INSERT INTO permission_set_permissions '
                '(permission_set_id, permission_id, granted) VALUES (?, ?, 1)',
                (set_id, old_ids[code]))
    # v344 之前默认集已持有 quality_inspection:read / create 的历史前提略过：
    # v344 只建权限行，v632 负责给默认集补齐授权。
    conn.execute(
        'INSERT INTO number_sequences (id, code, name, pattern, date_field, '
        "start_value, on_exhaust, status) VALUES (25, 'CASE_NO', '议题编号', "
        "'CASE-{DATE:yyyymm}-{SEQ:4}', 'created_at', 1, 'error', 'active')")


def _make_db(tmp_path, apply_v635=True):
    path = tmp_path / 'quality_single_source.db'
    conn = sqlite3.connect(str(path))
    create_tables(conn, list(TABLES))
    _seed_legacy(conn)
    conn.commit()
    conn.close()
    assert v344.migrate(str(path)) is True
    assert v632.migrate(str(path)) is True
    if apply_v635:
        assert v635.migrate(str(path)) is True
        assert v641.migrate(str(path)) is True
        assert v644.migrate(str(path)) is True
        assert v648.migrate(str(path)) is True
    return path


def _grants(conn, set_name):
    rows = conn.execute(
        'SELECT p.code FROM permission_set_permissions psp '
        'JOIN permission_sets ps ON ps.id=psp.permission_set_id '
        'JOIN permissions p ON p.id=psp.permission_id '
        'WHERE ps.name=? AND psp.granted=1', (set_name,)).fetchall()
    return {row[0] for row in rows}


def test_permissions_and_default_set_grants(tmp_path):
    path = _make_db(tmp_path)
    conn = sqlite3.connect(str(path))
    try:
        perms = {row[0] for row in conn.execute(
            "SELECT code FROM permissions WHERE code LIKE 'quality_%'")}
        assert perms == QUALITY_PERMISSIONS
        assert _grants(conn, '查看者') & QUALITY_PERMISSIONS == VIEWER_GRANTS
        assert _grants(conn, '编辑者') & QUALITY_PERMISSIONS == EDITOR_GRANTS
        assert 'quality_inspection:override_release' not in _grants(conn, '编辑者')
        assert 'quality_inspection:override_release' not in _grants(conn, '查看者')
        # T-Q5d：查看者不得持有 manage 授权
        viewer_grants = _grants(conn, '查看者') & QUALITY_PERMISSIONS
        assert 'quality_characteristic:manage' not in viewer_grants
        assert 'quality_plan:manage' not in viewer_grants
        assert 'quality_plan:approve' not in viewer_grants
        # P2-2：例外放行权限随 approve 授予编辑者，查看者不得持有
        assert 'quality_plan:override_supplier_qualification' in _grants(
            conn, '编辑者')
        assert 'quality_plan:override_supplier_qualification' not in viewer_grants
        # 默认权限集不再含旧 inspection* 授权，旧权限行仍保留
        for name in ('查看者', '编辑者'):
            assert not {c for c in _grants(conn, name)
                        if c.startswith('inspection')}
        old_rows = conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code LIKE 'inspection%'"
        ).fetchone()[0]
        assert old_rows >= 20
    finally:
        conn.close()


def test_quality_menus_upserted_and_old_menus_removed(tmp_path):
    path = _make_db(tmp_path)
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            'SELECT menu_code, parent_menu, show_in_sidebar, is_active, '
            'page_type, icon, sort_order, description, required_permissions, '
            'object_types, primary_object_type, bo_bindings '
            "FROM menus WHERE menu_code IN (%s) ORDER BY sort_order"
            % ','.join(['?'] * len(NEW_MENU_CODES)), NEW_MENU_CODES).fetchall()
        assert [row[0] for row in rows] == list(NEW_MENU_CODES)
        for row in rows:
            assert row[1] == 'quality-management'
            assert row[2] == 1 and row[3] == 1
            assert row[4] == 'object_list'
            assert row[5] and row[7]
            required = json.loads(row[8])
            assert required and all(code in QUALITY_PERMISSIONS
                                    for code in required)
            assert all(code.startswith('quality_') for code in required)
            # T-Q5d：菜单仅要求对应 read 码（查看者可见、创建按钮仍受 manage/create 控制）
            assert required == MENU_REQUIRED[row[0]], (row[0], required)
            object_types = json.loads(row[9])
            assert object_types
            assert row[10] in object_types
            bindings = json.loads(row[11])
            assert bindings and bindings[0]['bo_id'] == row[10]
        old = conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code IN (?, ?, ?)",
            OLD_MENU_CODES).fetchone()[0]
        assert old == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='quality-management'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_v632_rerun_idempotent_and_case_no_bound(tmp_path):
    path = _make_db(tmp_path, apply_v635=False)
    conn = sqlite3.connect(str(path))
    try:
        seq_id = conn.execute(
            "SELECT id FROM number_sequences WHERE code='CASE_NO'").fetchone()[0]
        bound = conn.execute(
            "SELECT number_sequence_id FROM case_types WHERE code='QUALITY'"
        ).fetchone()[0]
        assert bound == seq_id
        snapshot_sql = (
            'SELECT (SELECT COUNT(*) FROM permission_set_permissions), '
            '(SELECT COUNT(*) FROM menus), '
            "(SELECT required_permissions FROM menus WHERE menu_code='quality-characteristics'), "
            "(SELECT number_sequence_id FROM case_types WHERE code='QUALITY')")
        before = conn.execute(snapshot_sql).fetchone()
    finally:
        conn.close()

    assert v632.migrate(str(path)) is True
    assert v632.verify(str(path)) is True
    conn = sqlite3.connect(str(path))
    try:
        after = conn.execute(snapshot_sql).fetchone()
    finally:
        conn.close()
    assert after == before


def test_v635_enum_seed_idempotent_and_rollback(tmp_path):
    path = _make_db(tmp_path)
    # v641/v644/v648 在 v635 之后：逆序回滚隔离 v635 基线校验（v635.verify 精确校验编辑者授权集）
    assert v648.rollback(str(path)) is True
    assert v644.rollback(str(path)) is True
    assert v641.rollback(str(path)) is True
    conn = sqlite3.connect(str(path))
    try:
        for type_id, codes in (
                ('quality_inspection_type', {'receiving', 'inventory', 'production'}),
                ('quality_severity', {'critical', 'major', 'minor'})):
            assert conn.execute(
                'SELECT COUNT(*) FROM enum_types WHERE id=?', (type_id,)).fetchone()[0] == 1
            actual = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            assert actual == codes, (type_id, actual)
        snapshot_sql = (
            'SELECT (SELECT COUNT(*) FROM permissions), '
            '(SELECT COUNT(*) FROM permission_set_permissions), '
            '(SELECT COUNT(*) FROM enum_types), '
            '(SELECT COUNT(*) FROM enum_values), '
            "(SELECT required_permissions FROM menus WHERE menu_code='quality-inspections')")
        before = conn.execute(snapshot_sql).fetchone()
    finally:
        conn.close()

    assert v635.verify(str(path)) is True
    assert v635.migrate(str(path)) is True
    assert v635.verify(str(path)) is True
    conn = sqlite3.connect(str(path))
    try:
        after = conn.execute(snapshot_sql).fetchone()
    finally:
        conn.close()
    assert after == before

    assert v635.rollback(str(path)) is True
    # 回滚后恢复 v632 基线：v632.verify 通过，新权限/枚举已移除
    assert v632.verify(str(path)) is True
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code IN "
            "('quality_characteristic:read', 'quality_plan:read')").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_types WHERE id IN "
            "('quality_inspection_type', 'quality_severity')").fetchone()[0] == 0
    finally:
        conn.close()


def test_static_yaml_script_api_single_source():
    from meta.core import yaml_compat as yaml
    for name in ('inspection_characteristic.yaml', 'inspection_plan.yaml',
                 'inspection_plan_line.yaml', 'inspection.yaml',
                 'inspection_line.yaml', 'equipment_calibration.yaml',
                 'equipment_calibration_spec.yaml', 'sampling_plan.yaml'):
        data = yaml.safe_load(open(os.path.join(SCHEMA_DIR, name),
                                   encoding='utf-8').read())
        auth = (data.get('authorization') or {}).get('permissions') or {}
        for key, code in auth.items():
            assert code in QUALITY_PERMISSIONS, (name, key, code)

    script = open(os.path.join(REPO_ROOT, 'meta', 'scripts',
                               'init_menu_permissions.py'),
                  encoding='utf-8').read()
    for code in NEW_MENU_CODES:
        assert "'%s'" % code in script
    for code in OLD_MENU_CODES:
        assert not re.search(r"['\"]%s['\"]" % re.escape(code), script), code

    api = open(os.path.join(REPO_ROOT, 'meta', 'api',
                            'quality_inspection_api.py'),
               encoding='utf-8').read()
    constants = re.findall(
        r"^[A-Z_]+\s*=\s*'(quality_inspection:[a-z_]+)'", api, re.M)
    assert constants
    assert all(code in QUALITY_PERMISSIONS for code in constants)
    assert set(constants) == {
        'quality_inspection:read', 'quality_inspection:create',
        'quality_inspection:record', 'quality_inspection:complete',
        'quality_inspection:cancel',
    }


def test_v644_calibration_permissions_and_menus(tmp_path):
    """P2-4a：设备校准 4 条显式权限 + 默认集授权 + 2 条菜单；回滚可逆。"""
    path = _make_db(tmp_path)
    assert v644.verify(str(path)) is True
    assert v644.migrate(str(path)) is True
    assert v644.verify(str(path)) is True

    conn = sqlite3.connect(str(path))
    try:
        for code, _name in v644.PERMISSIONS:
            assert conn.execute(
                'SELECT COUNT(*) FROM permissions WHERE code=?', (code,)).fetchone()[0] == 1
        assert _grants(conn, '查看者') & set(v644.VIEWER_GRANTS) == set(v644.VIEWER_GRANTS)
        assert not (_grants(conn, '查看者') & {'quality_calibration:manage',
                                               'quality_calibration_spec:manage'})
        assert _grants(conn, '编辑者') & set(v644.EDITOR_GRANTS) == set(v644.EDITOR_GRANTS)
        for menu in v644.MENUS:
            row = conn.execute(
                'SELECT parent_menu, show_in_sidebar, required_permissions '
                'FROM menus WHERE menu_code=?', (menu['menu_code'],)).fetchone()
            assert row and row[0] == 'quality-management' and row[1] == 1
            assert json.loads(row[2]) == menu['required_permissions']
    finally:
        conn.close()

    assert v644.rollback(str(path)) is True
    assert v644.verify(str(path)) is False
    conn = sqlite3.connect(str(path))
    try:
        for code, _name in v644.PERMISSIONS:
            assert conn.execute(
                'SELECT COUNT(*) FROM permissions WHERE code=?', (code,)).fetchone()[0] == 0
        for menu in v644.MENUS:
            assert conn.execute(
                'SELECT COUNT(*) FROM menus WHERE menu_code=?',
                (menu['menu_code'],)).fetchone()[0] == 0
    finally:
        conn.close()


def test_v648_aql_sampling_plan_permissions_menu_param(tmp_path):
    """P2-5：AQL 抽样方案 2 权限 + 菜单 + enabled_methods 追加 aql；幂等且可回滚。"""
    path = _make_db(tmp_path)
    assert v648.verify(str(path)) is True
    rel = tmp_path / 'legacy_sampling.db'
    conn = sqlite3.connect(str(rel))
    create_tables(conn, list(TABLES))
    _seed_legacy(conn)
    conn.execute(
        "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
        "default_value, status) VALUES ('quality.sampling.enabled_methods', "
        "'启用的抽样方式', 'inventory', 'string', 'full,fixed,percentage', 'active')")
    param_id = conn.execute(
        "SELECT id FROM control_parameter_defs WHERE code="
        "'quality.sampling.enabled_methods'").fetchone()[0]
    conn.execute(
        "INSERT INTO control_parameter_values (control_parameter_id, value, status) "
        "VALUES (?, 'full,fixed,percentage', 'active')", (param_id,))
    conn.commit()
    conn.close()
    assert v344.migrate(str(rel)) is True
    assert v632.migrate(str(rel)) is True
    assert v635.migrate(str(rel)) is True
    assert v641.migrate(str(rel)) is True
    assert v644.migrate(str(rel)) is True
    assert v648.migrate(str(rel)) is True
    assert v648.verify(str(rel)) is True
    conn = sqlite3.connect(str(rel))
    try:
        assert conn.execute(
            "SELECT default_value FROM control_parameter_defs WHERE id=?",
            (param_id,)).fetchone()[0] == 'full,fixed,percentage,aql'
        assert conn.execute(
            "SELECT value FROM control_parameter_values WHERE control_parameter_id=?",
            (param_id,)).fetchone()[0] == 'full,fixed,percentage,aql'
    finally:
        conn.close()
    assert v648.migrate(str(rel)) is True
    conn = sqlite3.connect(str(rel))
    try:
        assert conn.execute(
            "SELECT default_value FROM control_parameter_defs WHERE id=?",
            (param_id,)).fetchone()[0] == 'full,fixed,percentage,aql'
        assert conn.execute(
            'SELECT COUNT(*) FROM menus WHERE menu_code=?',
            (v648.MENUS[0]['menu_code'],)).fetchone()[0] == 1
    finally:
        conn.close()

    conn = sqlite3.connect(str(path))
    try:
        for code, _name in v648.PERMISSIONS:
            assert conn.execute(
                'SELECT COUNT(*) FROM permissions WHERE code=?', (code,)).fetchone()[0] == 1
        assert _grants(conn, '查看者') & set(v648.VIEWER_GRANTS) == set(v648.VIEWER_GRANTS)
        assert 'quality_sampling_plan:manage' not in _grants(conn, '查看者')
        assert _grants(conn, '编辑者') & set(v648.EDITOR_GRANTS) == set(v648.EDITOR_GRANTS)
        for menu in v648.MENUS:
            row = conn.execute(
                'SELECT parent_menu, show_in_sidebar, required_permissions, '
                'primary_object_type FROM menus WHERE menu_code=?',
                (menu['menu_code'],)).fetchone()
            assert row and row[0] == 'quality-management' and row[1] == 1
            assert json.loads(row[2]) == menu['required_permissions']
            assert row[3] == 'sampling_plan'
    finally:
        conn.close()
    assert v648.rollback(str(path)) is True
    assert v648.verify(str(path)) is False
    conn = sqlite3.connect(str(path))
    try:
        for code, _name in v648.PERMISSIONS:
            assert conn.execute(
                'SELECT COUNT(*) FROM permissions WHERE code=?', (code,)).fetchone()[0] == 0
        for menu in v648.MENUS:
            assert conn.execute(
                'SELECT COUNT(*) FROM menus WHERE menu_code=?',
                (menu['menu_code'],)).fetchone()[0] == 0
    finally:
        conn.close()
    assert v648.rollback(str(rel)) is True
    conn = sqlite3.connect(str(rel))
    try:
        assert conn.execute(
            "SELECT default_value FROM control_parameter_defs WHERE id=?",
            (param_id,)).fetchone()[0] == 'full,fixed,percentage'
        assert conn.execute(
            "SELECT value FROM control_parameter_values WHERE control_parameter_id=?",
            (param_id,)).fetchone()[0] == 'full,fixed,percentage'
    finally:
        conn.close()


def test_v641_override_permission_and_params_seed(tmp_path):
    """P2-2：例外放行权限（仅授予 approve 持有集）+ 4 个资质门禁参数种子。"""
    path = _make_db(tmp_path)
    assert v641.verify(str(path)) is True
    assert v641.migrate(str(path)) is True
    assert v641.verify(str(path)) is True

    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE code=?',
            (v641.OVERRIDE_PERMISSION,)).fetchone()[0] == 1
        assert _grants(conn, '编辑者') & {v641.OVERRIDE_PERMISSION} == {
            v641.OVERRIDE_PERMISSION}
        assert not (_grants(conn, '查看者') & {v641.OVERRIDE_PERMISSION})
        defaults = dict(conn.execute(
            'SELECT code, default_value FROM control_parameter_defs '
            "WHERE code LIKE 'quality.qualification.%' "
            "OR code LIKE 'quality.inspection.require_supplier_qualification' "
            "OR code LIKE 'quality.inspection.qualification_%'").fetchall())
        assert defaults == {
            'quality.inspection.require_supplier_qualification': 'false',
            'quality.qualification.scope_map': '{}',
            'quality.inspection.qualification_check_at': 'approve',
            'quality.inspection.qualification_block_mode': 'block',
        }
    finally:
        conn.close()

    assert v641.rollback(str(path)) is True
    assert v641.verify(str(path)) is False
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE code=?',
            (v641.OVERRIDE_PERMISSION,)).fetchone()[0] == 0
    finally:
        conn.close()

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
