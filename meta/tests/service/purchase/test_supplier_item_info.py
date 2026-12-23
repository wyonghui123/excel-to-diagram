# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例在临时库手写最小主数据夹具，直接验证供应商物料信息解析/守卫口径。
"""供应商物料信息（supplier_item_info）解析 + 写入守卫 + 拦截器（P1 · T05）。

依据: docs/specs/spec-scm-sales-master-data-2026-12-19.md §3.2 / §3.4
覆盖：
  1. SupplierItemInfoService.resolve —— 组织优先级 / 有效期边界 / 停用过滤 /
     多命中 fail-closed / supplier_account_id 不进键 / 租户隔离
  2. SupplierItemInfoGuardService.validate_write —— 采购单位可换算、
     rate_table 指针（scope / status / supplier 一致）
  3. SupplierItemInfoGuardInterceptor —— 创建 / 更新合并旧行
"""
import os
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.core.tenant_context import tenant_scope
from meta.services.supplier_item_info_guard_interceptor import (
    SupplierItemInfoGuardInterceptor,
)
from meta.services.supplier_item_info_guard_service import (
    RATE_TABLE_INVALID,
    SupplierItemInfoGuardError,
    SupplierItemInfoGuardService,
)
from meta.services.supplier_item_info_service import (
    CONFLICT_CODE,
    SupplierItemInfoConflictError,
    SupplierItemInfoService,
)
from meta.tests import test_db_support as _tds

TENANT = 1

_SCHEMA = """
CREATE TABLE supplier_item_infos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER NOT NULL,
    purchase_org_id INTEGER,
    purchase_uom_id INTEGER,
    lead_time_days INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    rate_table_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    description TEXT
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40),
    item_type VARCHAR(32),
    base_uom INTEGER,
    sales_uom INTEGER,
    purchase_uom_id INTEGER,
    is_weighted INTEGER DEFAULT 0,
    status VARCHAR(16) DEFAULT 'active',
    item_group_id INTEGER,
    shelf_life_days INTEGER,
    batch_tracked INTEGER DEFAULT 0,
    serial_tracked INTEGER DEFAULT 0,
    structure_role VARCHAR(32),
    style_code VARCHAR(64),
    near_expiry_days INTEGER,
    min_remaining_shelf_life_days INTEGER
);
CREATE TABLE uoms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(64),
    status VARCHAR(16) DEFAULT 'active',
    uom_group_id INTEGER,
    decimal_places INTEGER DEFAULT 2
);
CREATE TABLE uom_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(64),
    base_uom_id INTEGER,
    status VARCHAR(16) DEFAULT 'active'
);
CREATE TABLE uom_conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uom_group_id INTEGER,
    uom_id INTEGER,
    factor REAL
);
CREATE TABLE item_uom_conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    item_id INTEGER,
    uom_id INTEGER,
    factor REAL,
    is_sales_uom INTEGER DEFAULT 0,
    level_no INTEGER DEFAULT 1
);
CREATE TABLE rate_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(200),
    scope_bo VARCHAR(200) DEFAULT 'sales_order',
    status VARCHAR(32),
    supplier_party_id INTEGER
);
"""


@pytest.fixture
def env():
    conn = _tds.new_compat_conn('supplier_item_info.db')
    conn.executescript(_SCHEMA)
    # 物料：基本单位 KG(10)，换算行 BOX(20) = 10 KG；L(30) 属另一组不可换算
    conn.execute(
        "INSERT INTO uoms (id, tenant_id, name, status, uom_group_id) VALUES "
        "(10, 1, 'KG', 'active', 1), (20, 1, 'BOX', 'active', 1), "
        "(30, 1, 'L', 'active', 2)")
    conn.execute(
        "INSERT INTO uom_groups (id, tenant_id, name, base_uom_id, status) "
        "VALUES (1, 1, '数量', 10, 'active'), (2, 1, '体积', 30, 'active')")
    conn.execute(
        "INSERT INTO uom_conversions (tenant_id, uom_group_id, uom_id, factor) "
        "VALUES (1, 1, 20, 10)")
    conn.execute(
        "INSERT INTO items (id, tenant_id, code, base_uom, status) "
        "VALUES (100, 1, 'IT-100', 10, 'active')")
    conn.execute(
        "INSERT INTO rate_tables (id, tenant_id, code, scope_bo, status, supplier_party_id) "
        "VALUES (700, 1, 'PL_PO_OK', 'purchase_order', 'approved', 501),"
        "       (701, 1, 'PL_SO', 'sales_order', 'approved', 501),"
        "       (702, 1, 'PL_PO_DRAFT', 'purchase_order', 'draft', 501),"
        "       (703, 1, 'PL_PO_OTHER', 'purchase_order', 'approved', 999)")
    conn.commit()
    yield conn
    conn.close()


def _add(conn, **kwargs):
    fields = {
        'tenant_id': TENANT, 'code': 'SII-1',
        'supplier_party_id': 501, 'supplier_account_id': None,
        'item_id': 100, 'purchase_org_id': None, 'purchase_uom_id': None,
        'lead_time_days': 7, 'min_order_qty': None, 'order_multiple': None,
        'rate_table_id': None, 'valid_from': None, 'valid_to': None,
        'status': 'active', 'description': None,
    }
    fields.update(kwargs)
    cols = ', '.join(fields.keys())
    marks = ', '.join('?' for _ in fields)
    cur = conn.execute(
        'INSERT INTO supplier_item_infos (%s) VALUES (%s)' % (cols, marks),
        list(fields.values()))
    conn.commit()
    return cur.lastrowid


@pytest.fixture(autouse=True)
def _tenant():
    with tenant_scope(TENANT):
        yield


# ─────────────────────────────────────────────────────────────────────────────
# 1. 解析（D12）
# ─────────────────────────────────────────────────────────────────────────────

class TestResolve:

    def test_exact_org_wins_over_global(self, env):
        _add(env, code='SII-GLOBAL', purchase_org_id=None, lead_time_days=9)
        _add(env, code='SII-ORG', purchase_org_id=10, lead_time_days=5)

        result = SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            purchase_org_id=10, on_date='2026-12-19')
        assert result['code'] == 'SII-ORG'
        assert result['lead_time_days'] == 5

    def test_falls_back_to_global_when_no_org_row(self, env):
        _add(env, code='SII-GLOBAL', purchase_org_id=None, lead_time_days=9)

        result = SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            purchase_org_id=11, on_date='2026-12-19')
        assert result['code'] == 'SII-GLOBAL'

    def test_other_org_row_not_applicable(self, env):
        _add(env, code='SII-ORG10', purchase_org_id=10)

        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            purchase_org_id=11, on_date='2026-12-19') is None

    def test_validity_boundaries_inclusive(self, env):
        _add(env, code='SII-BOUND',
             valid_from='2026-12-01', valid_to='2026-12-19')

        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-12-19')['code'] == 'SII-BOUND'
        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-12-20') is None
        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-11-30') is None

    def test_datetime_valid_from_boundary(self, env):
        _add(env, code='SII-DT', valid_from='2026-12-19 08:00:00')

        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-12-19')['code'] == 'SII-DT'

    def test_inactive_ignored(self, env):
        _add(env, code='SII-OFF', status='inactive')

        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-12-19') is None

    def test_conflict_same_priority_fail_closed(self, env):
        _add(env, code='SII-A', purchase_org_id=10)
        _add(env, code='SII-B', purchase_org_id=10)

        with pytest.raises(SupplierItemInfoConflictError) as e:
            SupplierItemInfoService.resolve(
                env, supplier_party_id=501, item_id=100,
                purchase_org_id=10, on_date='2026-12-19')
        assert e.value.code == CONFLICT_CODE
        assert e.value.rule == CONFLICT_CODE

    def test_supplier_account_not_part_of_key(self, env):
        """supplier_account_id 仅默认档案属性：同优先级仍判冲突，不按账户择优。"""
        _add(env, code='SII-ACC1', supplier_account_id=1)
        _add(env, code='SII-ACC2', supplier_account_id=2)

        with pytest.raises(SupplierItemInfoConflictError):
            SupplierItemInfoService.resolve(
                env, supplier_party_id=501, item_id=100,
                on_date='2026-12-19')

    def test_tenant_isolation(self, env):
        _add(env, code='SII-T2', tenant_id=2)

        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=100,
            on_date='2026-12-19') is None

    def test_missing_supplier_or_item_returns_none(self, env):
        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=None, item_id=100) is None
        assert SupplierItemInfoService.resolve(
            env, supplier_party_id=501, item_id=None) is None


# ─────────────────────────────────────────────────────────────────────────────
# 2. 写入守卫（D11 / D12）
# ─────────────────────────────────────────────────────────────────────────────

class TestWriteGuard:

    def test_valid_write_passes(self, env):
        SupplierItemInfoGuardService(env).validate_write({
            'supplier_party_id': 501, 'item_id': 100,
            'purchase_uom_id': 20, 'rate_table_id': 700})

    def test_inconvertible_purchase_uom_rejected(self, env):
        with pytest.raises(SupplierItemInfoGuardError) as e:
            SupplierItemInfoGuardService(env).validate_write({
                'supplier_party_id': 501, 'item_id': 100,
                'purchase_uom_id': 30})
        assert e.value.rule == 'purchase_uom_incompatible'
        assert e.value.field_name == 'purchase_uom_id'

    def test_rate_table_wrong_scope_rejected(self, env):
        with pytest.raises(SupplierItemInfoGuardError) as e:
            SupplierItemInfoGuardService(env).validate_write({
                'supplier_party_id': 501, 'item_id': 100,
                'rate_table_id': 701})
        assert e.value.rule == RATE_TABLE_INVALID

    def test_rate_table_not_approved_rejected(self, env):
        with pytest.raises(SupplierItemInfoGuardError) as e:
            SupplierItemInfoGuardService(env).validate_write({
                'supplier_party_id': 501, 'item_id': 100,
                'rate_table_id': 702})
        assert e.value.rule == RATE_TABLE_INVALID

    def test_rate_table_supplier_mismatch_rejected(self, env):
        with pytest.raises(SupplierItemInfoGuardError) as e:
            SupplierItemInfoGuardService(env).validate_write({
                'supplier_party_id': 501, 'item_id': 100,
                'rate_table_id': 703})
        assert e.value.rule == RATE_TABLE_INVALID

    def test_rate_table_missing_fail_open(self, env):
        SupplierItemInfoGuardService(env).validate_write({
            'supplier_party_id': 501, 'item_id': 100,
            'rate_table_id': 99999})


# ─────────────────────────────────────────────────────────────────────────────
# 3. 拦截器（创建 / 更新合并旧行）
# ─────────────────────────────────────────────────────────────────────────────

class TestInterceptor:

    @staticmethod
    def _ctx(env, action, params, old_data=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id='supplier_item_info'),
            action=action,
            object_id=params.get('id'),
            params=params,
            old_data=old_data or {},
            extra={},
            data_source=env,
        )

    def test_create_with_bad_rate_table_raises(self, env):
        ctx = self._ctx(env, 'crud_create', {
            'supplier_party_id': 501, 'item_id': 100, 'rate_table_id': 701})
        with pytest.raises(ValidationFailedError) as e:
            SupplierItemInfoGuardInterceptor().before_action(ctx)
        assert e.value.details[0]['rule'] == RATE_TABLE_INVALID

    def test_update_merges_old_row_supplier(self, env):
        ctx = self._ctx(
            env, 'crud_update', {'id': 1, 'rate_table_id': 703},
            old_data={'supplier_party_id': 501, 'item_id': 100})
        with pytest.raises(ValidationFailedError) as e:
            SupplierItemInfoGuardInterceptor().before_action(ctx)
        assert e.value.details[0]['rule'] == RATE_TABLE_INVALID

    def test_create_with_convertible_uom_passes(self, env):
        ctx = self._ctx(env, 'crud_create', {
            'supplier_party_id': 501, 'item_id': 100,
            'purchase_uom_id': 20, 'rate_table_id': 700})
        assert SupplierItemInfoGuardInterceptor().before_action(ctx) is None


# ─────────────────────────────────────────────────────────────────────────────
# 4. YAML 元数据契约与记录级校验（spec §3.4 ⑤ / §3.2.1）
# ─────────────────────────────────────────────────────────────────────────────

def _sii_meta():
    from meta import get_meta_object
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    schema_dir = get_yaml_schema_dir()
    if schema_dir and not registry._initialized:
        register_from_directory(schema_dir)
    return get_meta_object('supplier_item_info')


class TestYamlContract:

    def test_metadata_declaration(self):
        meta = _sii_meta()
        assert meta.table_name == 'supplier_item_infos'
        assert meta.tenancy == 'tenant'
        assert (meta.org_scope or {}).get('mode') == 'global'
        field_ids = {f.id for f in meta.fields}
        assert {'code', 'supplier_party_id', 'item_id', 'purchase_uom_id',
                'lead_time_days', 'min_order_qty', 'order_multiple',
                'rate_table_id', 'valid_from', 'valid_to', 'status'} <= field_ids
        # D10：供应商料号单一事实归 item_xrefs，本对象不存 supplier_part_no
        assert 'supplier_part_no' not in field_ids

    def test_required_field_metadata(self):
        meta = _sii_meta()
        fields = {f.id: f for f in meta.fields}
        for name in ('code', 'supplier_party_id', 'item_id'):
            assert fields[name].required is True

    def test_date_order_rejected(self):
        from meta.core.record_validations import validate_record
        meta = _sii_meta()
        base = {'code': 'SII-1', 'supplier_party_id': 501, 'item_id': 100}
        assert validate_record(
            meta, dict(base, valid_from='2026-12-10',
                       valid_to='2026-12-01')) != []
        assert validate_record(
            meta, dict(base, valid_from='2026-12-01',
                       valid_to='2026-12-10')) == []

    def test_numeric_constraints_declared_and_enforced(self):
        from meta.core.metadata_driven_validator import MetadataDrivenValidator
        meta = _sii_meta()
        fields = {f.id: f for f in meta.fields}
        validator = MetadataDrivenValidator(None)

        lead = fields['lead_time_days']
        assert validator._check_numeric_range(lead, -1, 'lead_time_days') != []
        assert validator._check_numeric_range(lead, 0, 'lead_time_days') == []

        moq = fields['min_order_qty']
        assert validator._check_numeric_range(moq, 0, 'min_order_qty') != []
        assert validator._check_numeric_range(moq, 0.5, 'min_order_qty') == []

        multiple = fields['order_multiple']
        assert validator._check_numeric_range(multiple, -2, 'order_multiple') != []
        assert validator._check_numeric_range(multiple, 2, 'order_multiple') == []

    def test_status_enum_validated(self):
        from meta.core.metadata_driven_validator import MetadataDrivenValidator
        meta = _sii_meta()
        status = next(f for f in meta.fields if f.id == 'status')
        validator = MetadataDrivenValidator(None)
        assert validator._check_enum_values(status, 'bogus', 'status') != []
        assert validator._check_enum_values(status, 'active', 'status') == []
        assert validator._check_enum_values(status, 'inactive', 'status') == []


# ─────────────────────────────────────────────────────────────────────────────
# 5. 通用 BO CRUD 冒烟（含 tenant_id）
# ─────────────────────────────────────────────────────────────────────────────

_BO_DDL = """
CREATE TABLE supplier_item_infos (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER NOT NULL,
    purchase_org_id INTEGER,
    purchase_uom_id INTEGER,
    lead_time_days INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    rate_table_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
);
"""


@pytest.fixture
def bo_env(tmp_path, monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')
    from meta.core.bo_framework import BOFramework
    from meta.core.datasource import get_data_source
    from meta.core.db_config_detector import detect_runtime_config
    from meta.core.interceptors.persistence_interceptor import (
        PersistenceInterceptor,
    )
    from meta.core.table_name_validator import invalidate_cache
    from meta.tests.shared.db_schema import create_audit_logs

    db_path = str(tmp_path / 'sii_bo.db')
    ds = get_data_source('sqlite', database=db_path)
    detect_runtime_config(db_path)
    ds.execute(_BO_DDL)
    create_audit_logs(ds)
    ds.execute('CREATE VIEW IF NOT EXISTS v_audit_all AS SELECT * FROM audit_logs')
    ds.commit()
    invalidate_cache()
    _sii_meta()  # 确保 YAML 注册
    fw = BOFramework(data_source=ds)
    fw.register_interceptor(PersistenceInterceptor())
    yield SimpleNamespace(fw=fw, ds=ds)
    ds.disconnect()


class TestGenericBOCrud:

    def test_create_read_update_delete(self, bo_env):
        created = bo_env.fw.create('supplier_item_info', {
            'code': 'SII-BO-001',
            'supplier_party_id': 501,
            'item_id': 100,
            'lead_time_days': 7,
            'valid_from': '2026-12-01',
            'valid_to': '2026-12-31',
        })
        assert created.success, created.message
        record_id = created.data['id']
        row = bo_env.ds.find_by_id('supplier_item_infos', record_id)
        assert row is not None
        assert row['tenant_id'] == TENANT
        assert row['status'] == 'active'

        read = bo_env.fw.read('supplier_item_info', record_id)
        assert read.success, read.message
        assert read.data['code'] == 'SII-BO-001'

        updated = bo_env.fw.update(
            'supplier_item_info', record_id,
            {'lead_time_days': 10, 'purchase_org_id': 10})
        assert updated.success, updated.message
        row = bo_env.ds.find_by_id('supplier_item_infos', record_id)
        assert row['lead_time_days'] == 10
        assert row['purchase_org_id'] == 10

        deleted = bo_env.fw.delete('supplier_item_info', record_id)
        assert deleted.success, deleted.message
        assert bo_env.ds.find_by_id('supplier_item_infos', record_id) is None

    def test_create_missing_required_rejected(self, bo_env):
        created = bo_env.fw.create('supplier_item_info', {'code': 'SII-BAD'})
        assert not created.success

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
