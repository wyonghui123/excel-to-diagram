# ALLOW_RAW_SQL: S17 种子用例在临时库直插前置主数据（组织/单位/物料/物料组/往来/地点）。
# -*- coding: utf-8 -*-
"""S17 质量主数据种子（T-Q2）幂等 / verify / cleanup / 主库保护测试。"""
from __future__ import annotations

import os
import sqlite3
import sys

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

_SEED_TABLES = (
    'orgs', 'uoms', 'items', 'item_groups', 'locations', 'parties',
    'party_relations', 'inspection_characteristics', 'inspection_plans',
    'inspection_plan_lines', 'inspections', 'inspection_lines',
    'control_parameter_defs', 'control_parameter_values', 'number_sequences',
)

ITEM_CODE = 'SCN-TEST-ITEM-001'
SITE_CODE = 'SCN-QC-SUP-SITE-001'
PLAN_NAMES = ('SCN-QC-PLAN-ITEM', 'SCN-QC-PLAN-CAT-SITE')
CHAR_CODES = (
    'SCN-QC-CHAR-DIM', 'SCN-QC-CHAR-PACK',
    'SCN-QC-CHAR-SEAL', 'SCN-QC-CHAR-DATE',
)


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _import_seed_script():
    scripts_dir = os.path.abspath(os.path.join(
        os.path.dirname(__file__), '..', '..', '..', '..', 'meta', 'scripts'))
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import init_quality_master_seed
    return init_quality_master_seed


def _make_db(tmp_path, *, with_item=True, with_vendor=True,
             with_group=True) -> str:
    path = tmp_path / 'seed_quality_master.db'
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    create_tables(conn, list(_SEED_TABLES))
    conn.execute(
        "INSERT INTO orgs (id, code, name, org_type, status) "
        "VALUES (1, 'ORG-1', '总部', 'company', 'active')")
    conn.execute(
        "INSERT INTO uoms (id, code, name, uom_group_id) "
        "VALUES (2, 'FEA', '个', 1)")
    conn.execute(
        "INSERT INTO item_groups (id, code, name, status) "
        "VALUES (4, 'FEIG1', '前端验证物料组', 'active')"
        if with_group else
        "INSERT INTO item_groups (id, code, name, status) "
        "VALUES (5, 'OTHER-G', '其他组', 'active')")
    if with_item:
        conn.execute(
            "INSERT INTO items (id, code, name, item_type, item_group_id, "
            "base_uom, inspection_required, batch_tracked, serial_tracked, "
            "status) VALUES (100, ?, 'SCN 演示物料', 'goods', 4, 2, 0, 0, 0, "
            "'active')", (ITEM_CODE,))
    if with_vendor:
        conn.execute(
            "INSERT INTO parties (id, code, name, party_type, status) "
            "VALUES (8, 'SCN-VENDOR-001', 'SCN 演示供应商', 'organization', "
            "'active')")
        conn.execute(
            "INSERT INTO party_relations (id, party1_id, party2_id, role, "
            "internal_mark, status) VALUES (1, 8, 9, 'vendor', 'external', "
            "'active')")
    conn.execute(
        "INSERT INTO locations (id, code, name, location_type, object_level, "
        "serials_allowed, status) VALUES (1, 'SITE-KEEP', '保留厂区', 'site', "
        "1, 0, 'active')")
    conn.commit()
    conn.close()
    return str(path)


def _count(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_seed_creates_all_and_is_idempotent(tmp_path):
    seed_mod = _import_seed_script()
    path = _make_db(tmp_path)
    first = seed_mod.seed_quality_master_data(path)
    assert first['errors'] == 0
    assert first['created'] > 0
    assert first['idempotent'] is False

    conn = sqlite3.connect(path)
    try:
        site = conn.execute(
            'SELECT location_type, party_id FROM locations WHERE code=?',
            (SITE_CODE,)).fetchone()
        assert site == ('supplier_site', 8)
        chars = conn.execute(
            'SELECT code, data_type, status, uom_id, target_value, '
            'lower_limit, upper_limit, created_at, created_by, updated_by '
            'FROM inspection_characteristics ORDER BY code').fetchall()
        assert [row[0] for row in chars] == sorted(CHAR_CODES)
        by_code = {row[0]: row for row in chars}
        assert by_code['SCN-QC-CHAR-DIM'][1:3] == ('numeric', 'active')
        assert by_code['SCN-QC-CHAR-DIM'][3] == 2
        assert by_code['SCN-QC-CHAR-PACK'][1] == 'text'
        assert by_code['SCN-QC-CHAR-SEAL'][1] == 'boolean'
        assert by_code['SCN-QC-CHAR-DATE'][1] == 'date'
        for row in chars:
            assert row[7] is None and row[8] is None and row[9] is None

        plans = conn.execute(
            'SELECT id, name, plan_no, status, version, approved_scope_key, '
            'approved_at, approved_by, item_id, item_category_id, supplier_id, '
            'supplier_site_id, priority, created_at, created_by, updated_by '
            'FROM inspection_plans ORDER BY name').fetchall()
        assert [row[1] for row in plans] == sorted(PLAN_NAMES)
        site_id = conn.execute(
            'SELECT id FROM locations WHERE code=?', (SITE_CODE,)).fetchone()[0]
        for row in plans:
            assert row[3] == 'approved'
            assert row[4] == 1
            assert row[7] is None  # approved_by 由服务写（未传 user_id）
            assert row[5] and row[6]
            assert row[13] is None and row[14] is None and row[15] is None
            assert seed_mod.PLAN_NO_PATTERN.match(row[2])
            if row[1] == 'SCN-QC-PLAN-ITEM':
                assert row[8] == 100 and row[9] is None
                assert row[10] is None and row[11] is None and row[12] == 100
            else:
                assert row[8] is None and row[9] == 4
                assert row[10] == 8 and row[11] == site_id and row[12] == 200
        for name, expected_lines in (('SCN-QC-PLAN-ITEM', 3),
                                     ('SCN-QC-PLAN-CAT-SITE', 2)):
            plan_id = conn.execute(
                'SELECT id FROM inspection_plans WHERE name=?', (name,)).fetchone()[0]
            assert _count(
                conn, 'SELECT COUNT(*) FROM inspection_plan_lines WHERE plan_id=?',
                (plan_id,)) == expected_lines
        dim_line = conn.execute(
            'SELECT l.lower_limit, l.upper_limit FROM inspection_plan_lines l '
            'JOIN inspection_plans p ON p.id=l.plan_id '
            'JOIN inspection_characteristics c ON c.id=l.characteristic_id '
            "WHERE p.name='SCN-QC-PLAN-ITEM' AND c.code='SCN-QC-CHAR-DIM'"
        ).fetchone()
        assert dim_line == (99, 101)

        item = conn.execute(
            'SELECT inspection_required, batch_tracked, serial_tracked '
            'FROM items WHERE id=100').fetchone()
        assert item == (1, 0, 0)
        # 未新建物料/供应商/物料组/组织，未触碰保留地点
        assert _count(conn, 'SELECT COUNT(*) FROM items') == 1
        assert _count(conn, 'SELECT COUNT(*) FROM parties') == 1
        assert _count(conn, 'SELECT COUNT(*) FROM item_groups') == 1
        assert _count(conn, 'SELECT COUNT(*) FROM orgs') == 1
        assert _count(conn, 'SELECT COUNT(*) FROM locations') == 2
        assert _count(conn, 'SELECT COUNT(*) FROM inspections') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_lines') == 0
    finally:
        conn.close()

    second = seed_mod.seed_quality_master_data(path)
    assert second['idempotent'] is True
    assert second['created'] == 0
    assert second['errors'] == 0
    conn = sqlite3.connect(path)
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_characteristics') == 4
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_plans') == 2
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_plan_lines') == 5
    finally:
        conn.close()


def test_verify_passes_then_cleanup_fails_and_resets(tmp_path):
    seed_mod = _import_seed_script()
    path = _make_db(tmp_path)
    seed_mod.seed_quality_master_data(path)
    assert seed_mod.verify_quality_master_data(path) is True

    deleted = seed_mod.cleanup_quality_master_data(path)
    assert deleted['inspection_plan_lines'] == 5
    assert deleted['inspection_plans'] == 2
    assert deleted['inspection_characteristics'] == 4
    assert deleted['locations'] == 1
    assert deleted['items_inspection_required_reset'] == 1
    conn = sqlite3.connect(path)
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_characteristics') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_plans') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_plan_lines') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM items') == 1
        assert conn.execute(
            'SELECT inspection_required FROM items WHERE id=100').fetchone()[0] == 0
        assert _count(
            conn, "SELECT COUNT(*) FROM locations WHERE code='SITE-KEEP'") == 1
    finally:
        conn.close()
    assert seed_mod.verify_quality_master_data(path) is False

    seed_mod.seed_quality_master_data(path)
    assert seed_mod.verify_quality_master_data(path) is True
    deleted_again = seed_mod.cleanup_quality_master_data(path)
    assert deleted_again['inspection_plans'] == 2


def test_reset_recreates_and_verify_passes(tmp_path):
    seed_mod = _import_seed_script()
    path = _make_db(tmp_path)
    seed_mod.seed_quality_master_data(path)
    result = seed_mod.reset_quality_master_data(path)
    assert result['created'] > 0 and result['errors'] == 0
    assert seed_mod.verify_quality_master_data(path) is True


def test_missing_prerequisites_error_without_creating_data(tmp_path):
    seed_mod = _import_seed_script()

    path = _make_db(tmp_path / 'no_item', with_item=False)
    with pytest.raises(seed_mod.SeedError) as exc:
        seed_mod.seed_quality_master_data(path)
    assert 'SCN-' in str(exc.value) and 'item' in str(exc.value).lower() or '物料' in str(exc.value)
    conn = sqlite3.connect(path)
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM items') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_characteristics') == 0
    finally:
        conn.close()

    path = _make_db(tmp_path / 'no_vendor', with_vendor=False)
    with pytest.raises(seed_mod.SeedError):
        seed_mod.seed_quality_master_data(path)
    conn = sqlite3.connect(path)
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM parties') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM locations') == 1
    finally:
        conn.close()

    path = _make_db(tmp_path / 'no_group', with_group=False)
    with pytest.raises(seed_mod.SeedError):
        seed_mod.seed_quality_master_data(path)
    conn = sqlite3.connect(path)
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM item_groups') == 1
        assert _count(conn, 'SELECT COUNT(*) FROM inspection_plans') == 0
    finally:
        conn.close()


def test_cli_refuses_main_db_without_allow_main(tmp_path):
    seed_mod = _import_seed_script()
    main_db = os.path.join(seed_mod.PROJECT_ROOT, 'meta', 'architecture.db')
    code = seed_mod._main(['init', '--db-path', main_db])
    assert code != 0

    path = _make_db(tmp_path)
    assert seed_mod._main(['init', '--db-path', path, '--allow-main']) == 0
    assert seed_mod._main(['init', '--db-path', path, '--verify']) == 0
    assert seed_mod._main(['init', '--db-path', path, '--cleanup']) == 0
    assert seed_mod._main(['init', '--db-path', path, '--verify']) == 1

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
