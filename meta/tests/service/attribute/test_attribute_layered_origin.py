# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例自建最小属性表 DDL 并 raw SQL 写入三层来源行以验证解析优先级。
"""CD-6：属性字典三层来源（platform < extension < tenant）解析与 provenance 测试。

依据: docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md §9 决策 6
      - 平台默认 < 扩展包基线（origin=extension + source_package_code/version） < 租户覆盖
      - 同层 item_group > object；同租户同 code 允许 baseline 与 override 并存
"""
from __future__ import annotations

import pytest

from meta.core.attribute_origin import (
    ATTRIBUTE_ORIGINS,
    ORIGIN_EXTENSION,
    ORIGIN_PLATFORM,
    ORIGIN_RANK,
    ORIGIN_TENANT,
    baseline_provenance,
    effective_origin,
    normalize_origin,
    row_layer_rank,
)
from meta.core.attribute_provider import (AttributeProvider, SOURCE_VALUE)
from meta.services.attribute_scope_service import AttributeScopeService
from meta.services.item_group_attribute_service import ItemGroupAttributeService

pytestmark = pytest.mark.unit


DDL = [
    "CREATE TABLE attribute_definitions ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER DEFAULT 0,"
    " code TEXT, name TEXT, data_type TEXT DEFAULT 'string',"
    " usage_class TEXT DEFAULT 'descriptive', status TEXT DEFAULT 'active',"
    " revision INTEGER DEFAULT 1,"
    " origin TEXT NOT NULL DEFAULT 'tenant',"
    " source_package_code TEXT NOT NULL DEFAULT '',"
    " source_package_version TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE attribute_scopes ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER DEFAULT 0,"
    " attribute_id INTEGER, scope_type TEXT DEFAULT 'object', scope_ref TEXT,"
    " required_flag INTEGER DEFAULT 0, seq INTEGER DEFAULT 10,"
    " status TEXT DEFAULT 'active',"
    " origin TEXT NOT NULL DEFAULT 'tenant',"
    " source_package_code TEXT NOT NULL DEFAULT '',"
    " source_package_version TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE item_attribute_values ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER,"
    " attribute_id INTEGER, attr_code TEXT, org_id INTEGER,"
    " value_text TEXT, value_number REAL, value_boolean INTEGER,"
    " value_date TEXT, value_datetime TEXT)",
]


@pytest.fixture()
def ds(tmp_path):
    from meta.tests import test_db_support as _tds

    adapter = _tds.new_compat_conn()
    for ddl in DDL:
        adapter.execute(ddl)
    yield adapter
    adapter.close()


def _insert(ds, table, **values):
    from meta.tests.factories._raw_sql_bridge import insert
    return insert(ds, table, **values).lastrowid


def _definition(ds, code, *, tenant_id=0, origin=None, package_code='',
                version='', revision=1, data_type='string',
                usage_class='descriptive', status='active'):
    origin = origin or (
        ORIGIN_PLATFORM if tenant_id == 0 else ORIGIN_TENANT)
    return _insert(
        ds, 'attribute_definitions', tenant_id=tenant_id, code=code,
        name=code, data_type=data_type, usage_class=usage_class,
        status=status, revision=revision, origin=origin,
        source_package_code=package_code, source_package_version=version)


def _scope(ds, attribute_id, *, tenant_id=0, origin=None, package_code='',
           scope_type='object', scope_ref='party', required=False,
           version=''):
    origin = origin or (
        ORIGIN_PLATFORM if tenant_id == 0 else ORIGIN_TENANT)
    return _insert(
        ds, 'attribute_scopes', tenant_id=tenant_id,
        attribute_id=attribute_id, scope_type=scope_type, scope_ref=scope_ref,
        required_flag=1 if required else 0, status='active', origin=origin,
        source_package_code=package_code, source_package_version=version)


def test_origin_owner_contract():
    assert ATTRIBUTE_ORIGINS == (
        ORIGIN_PLATFORM, ORIGIN_EXTENSION, ORIGIN_TENANT)
    assert ORIGIN_RANK[ORIGIN_PLATFORM] < ORIGIN_RANK[ORIGIN_EXTENSION] \
        < ORIGIN_RANK[ORIGIN_TENANT]
    assert baseline_provenance('acme.attr', '2.0.0') == {
        'origin': 'extension',
        'source_package_code': 'acme.attr',
        'source_package_version': '2.0.0',
    }
    assert normalize_origin('ghost', tenant_id=5) == ORIGIN_TENANT
    assert normalize_origin('extension', tenant_id=0) == ORIGIN_PLATFORM
    assert effective_origin({'tenant_id': 0, 'origin': 'tenant'}) \
        == ORIGIN_PLATFORM
    assert row_layer_rank({'tenant_id': 5, 'origin': 'extension'}) == 1
    assert row_layer_rank({'tenant_id': 5, 'origin': 'tenant'}) == 2


def test_scope_three_layers_and_item_group_priority(ds):
    platform_def = _definition(ds, 'paint_color', tenant_id=0,
                               origin=ORIGIN_PLATFORM, revision=1)
    ext_def = _definition(ds, 'paint_color', tenant_id=7,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0', revision=2)
    tenant_def = _definition(ds, 'paint_color', tenant_id=7,
                             origin=ORIGIN_TENANT, revision=3)
    _scope(ds, platform_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           required=False)
    _scope(ds, platform_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           scope_type='item_group', scope_ref='G1', required=True)
    _scope(ds, ext_def, tenant_id=7, origin=ORIGIN_EXTENSION,
           package_code='acme.attr', required=True)
    _scope(ds, ext_def, tenant_id=7, origin=ORIGIN_EXTENSION,
           package_code='acme.attr', scope_type='item_group',
           scope_ref='G1', required=True)
    _scope(ds, tenant_def, tenant_id=7, origin=ORIGIN_TENANT,
           required=True)
    _scope(ds, tenant_def, tenant_id=7, origin=ORIGIN_TENANT,
           scope_type='item_group', scope_ref='G1', required=False)

    svc = AttributeScopeService(ds)
    resolved = svc.resolve(7, 'party', 'G1')
    assert resolved == {
        tenant_def: {
            'required': False,
            'scope_type': 'item_group',
            'scope_ref': 'G1',
            'tenant_id': 7,
        }
    }
    object_only = svc.resolve(7, 'party')
    assert object_only[tenant_def]['required'] is True
    assert object_only[tenant_def]['scope_type'] == 'object'
    assert svc.required_attribute_ids(7, 'party', 'G1') == []


def test_scope_extension_shadows_platform_and_same_layer_item_group(ds):
    # 平台对象级必填；扩展包基线对象级可选 → 扩展层胜出
    plat_def = _definition(ds, 'finish', tenant_id=0,
                           origin=ORIGIN_PLATFORM)
    ext_def = _definition(ds, 'finish', tenant_id=9,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0')
    _scope(ds, plat_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           required=True)
    _scope(ds, ext_def, tenant_id=9, origin=ORIGIN_EXTENSION,
           package_code='acme.attr', required=False)

    # 同层（平台层）item_group 覆盖 object
    unit_def = _definition(ds, 'unit', tenant_id=0,
                           origin=ORIGIN_PLATFORM)
    _scope(ds, unit_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           required=False)
    _scope(ds, unit_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           scope_type='item_group', scope_ref='G2', required=True)

    svc = AttributeScopeService(ds)
    resolved = svc.resolve(9, 'party', 'G2')
    assert resolved[ext_def]['required'] is False
    assert resolved[unit_def]['required'] is True
    assert set(resolved) == {ext_def, unit_def}
    assert svc.required_attribute_ids(9, 'party', 'G2') == [unit_def]


def test_scope_tenant_override_inherits_baseline_scope_keyed_by_effective_def(ds):
    platform_def = _definition(ds, 'weight', tenant_id=0,
                               origin=ORIGIN_PLATFORM)
    ext_def = _definition(ds, 'weight', tenant_id=7,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0')
    tenant_def = _definition(ds, 'weight', tenant_id=7,
                             origin=ORIGIN_TENANT)
    _scope(ds, platform_def, tenant_id=0, origin=ORIGIN_PLATFORM,
           required=False)
    _scope(ds, ext_def, tenant_id=7, origin=ORIGIN_EXTENSION,
           package_code='acme.attr', required=True)

    # 租户覆盖定义行无自有范围行 → 继承基线范围，但结果键映射到生效定义 id
    resolved = AttributeScopeService(ds).resolve(7, 'party')
    assert list(resolved) == [tenant_def]
    assert resolved[tenant_def]['required'] is True


def test_provider_definition_layer_priority(ds):
    platform_def = _definition(ds, 'color', tenant_id=0,
                               origin=ORIGIN_PLATFORM, revision=1)
    ext_def = _definition(ds, 'color', tenant_id=5,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0', revision=2)
    tenant_def = _definition(ds, 'color', tenant_id=5,
                             origin=ORIGIN_TENANT, revision=3)
    for def_id, code, value in (
            (platform_def, 'color', 'plat'),
            (ext_def, 'color', 'ext'),
            (tenant_def, 'color', 'tenant')):
        _insert(ds, 'item_attribute_values', item_id=100,
                attribute_id=def_id, attr_code=code, value_text=value)

    provider = AttributeProvider(ds, tenant_id=5)
    entry = provider.resolve('item', [100], ['color'])['100']['color']
    assert entry['source'] == SOURCE_VALUE
    assert entry['value'] == 'tenant'
    assert entry['definition_id'] == tenant_def
    assert entry['definition_version'] == 3

    # 去掉租户覆盖 → 扩展包基线生效
    ds.execute('DELETE FROM attribute_definitions WHERE id = ?', (tenant_def,))
    AttributeProvider.invalidate()
    provider2 = AttributeProvider(ds, tenant_id=5)
    entry2 = provider2.resolve('item', [100], ['color'])['100']['color']
    assert entry2['value'] == 'ext'
    assert entry2['definition_id'] == ext_def
    assert entry2['definition_version'] == 2

    # 再去掉基线 → 平台默认生效
    ds.execute('DELETE FROM attribute_definitions WHERE id = ?', (ext_def,))
    AttributeProvider.invalidate()
    provider3 = AttributeProvider(ds, tenant_id=5)
    entry3 = provider3.resolve('item', [100], ['color'])['100']['color']
    assert entry3['value'] == 'plat'
    assert entry3['definition_id'] == platform_def


def test_provider_value_falls_back_across_definition_layers(ds):
    """CD-6a：旧层定义 id 上的值在新增扩展基线/租户覆盖后仍可读，写路径不变。"""
    platform_def = _definition(ds, 'color', tenant_id=0,
                               origin=ORIGIN_PLATFORM, revision=1)
    _insert(ds, 'item_attribute_values', item_id=200,
            attribute_id=platform_def, attr_code='color',
            value_text='plat-only')
    AttributeProvider.invalidate()
    entry = AttributeProvider(
        ds, tenant_id=5).resolve('item', [200], ['color'])['200']['color']
    assert entry['value'] == 'plat-only'
    assert entry['definition_id'] == platform_def

    # 安装扩展包基线（新定义行、无自有值）→ 旧平台值仍可读，归属生效定义
    ext_def = _definition(ds, 'color', tenant_id=5,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0', revision=2)
    AttributeProvider.invalidate()
    entry = AttributeProvider(
        ds, tenant_id=5).resolve('item', [200], ['color'])['200']['color']
    assert entry['value'] == 'plat-only'
    assert entry['definition_id'] == ext_def
    assert entry['definition_version'] == 2

    # 再建租户覆盖定义（仍无自有值）→ 继续回落；一旦覆盖层写入新值则覆盖层优先
    tenant_def = _definition(ds, 'color', tenant_id=5,
                             origin=ORIGIN_TENANT, revision=3)
    AttributeProvider.invalidate()
    entry = AttributeProvider(
        ds, tenant_id=5).resolve('item', [200], ['color'])['200']['color']
    assert entry['value'] == 'plat-only'
    assert entry['definition_id'] == tenant_def

    _insert(ds, 'item_attribute_values', item_id=200,
            attribute_id=tenant_def, attr_code='color',
            value_text='tenant-value')
    AttributeProvider.invalidate()
    entry = AttributeProvider(
        ds, tenant_id=5).resolve('item', [200], ['color'])['200']['color']
    assert entry['value'] == 'tenant-value'
    assert entry['definition_id'] == tenant_def


def test_provider_available_variables_dedupes_by_layer(ds):
    platform_def = _definition(ds, 'color', tenant_id=0,
                               origin=ORIGIN_PLATFORM)
    ext_def = _definition(ds, 'color', tenant_id=5,
                          origin=ORIGIN_EXTENSION, package_code='acme.attr',
                          version='1.0.0')
    tenant_def = _definition(ds, 'color', tenant_id=5,
                             origin=ORIGIN_TENANT)
    _scope(ds, platform_def, tenant_id=0, origin=ORIGIN_PLATFORM)
    _scope(ds, ext_def, tenant_id=5, origin=ORIGIN_EXTENSION,
           package_code='acme.attr')
    _scope(ds, tenant_def, tenant_id=5, origin=ORIGIN_TENANT)

    variables = AttributeProvider(ds, tenant_id=5).available_variables('party')
    assert len(variables) == 1
    assert variables[0]['code'] == 'color'
    assert variables[0]['attribute_id'] == tenant_def
    assert variables[0]['origin'] == ORIGIN_TENANT


def test_item_group_baseline_and_tenant_override_coexist():
    from meta.core.tenant_context import tenant_scope
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.mocks import MemDataSource
    from meta.tests.shared.schema_subset import create_tables

    conn = _tds.new_compat_conn()
    try:
        create_tables(conn, ['item_groups', 'attribute_definitions',
                             'enum_values', 'item_group_attributes'])
        ds = MemDataSource(conn)
        for group_id, code, parent_id in ((1, 'G1', None),
                                          (2, 'G2', 1)):
            ds.insert('item_groups', {
                'id': group_id, 'code': code, 'name': code,
                'parent_id': parent_id, 'status': 'active'})
        for attr_id, tenant_id, origin, package_code in (
                (1, 1, ORIGIN_PLATFORM, ''),
                (2, 1, ORIGIN_EXTENSION, 'acme.attr'),
                (3, 1, ORIGIN_TENANT, '')):
            ds.insert('attribute_definitions', {
                'id': attr_id, 'tenant_id': 0 if attr_id == 1 else tenant_id,
                'code': 'paint_color', 'name': '颜色',
                'data_type': 'string', 'usage_class': 'descriptive',
                'value_domain_type': 'none', 'status': 'active',
                'revision': 1, 'multi_value_flag': 0,
                'is_configurable': 0, 'origin': origin,
                'source_package_code': package_code,
                'source_package_version': '1.0.0' if package_code else ''})
        svc = ItemGroupAttributeService(ds)
        with tenant_scope(1):
            baseline = svc.upsert(
                {'item_group_id': 1, 'attribute_code': 'paint_color',
                 'is_required': True, 'display_order': 5},
                origin=ORIGIN_EXTENSION, source_package_code='acme.attr',
                source_package_version='1.0.0')
            assert baseline['origin'] == ORIGIN_EXTENSION
            assert baseline['source_package_code'] == 'acme.attr'

            override = svc.upsert({
                'item_group_id': 1, 'attribute_code': 'paint_color',
                'is_required': False})
            assert override['origin'] == ORIGIN_TENANT
            assert override['id'] != baseline['id']
            assert override['source_package_code'] == ''

            rows = ds.query(
                'SELECT * FROM item_group_attributes '
                'WHERE item_group_id = 1 AND attribute_code = ?',
                ['paint_color'])
            assert len(rows) == 2

            # 生效模板取租户覆盖（同层 item_group 内 origin 优先）
            listed = svc.list_for_group(1)
            assert len(listed) == 1
            assert listed[0]['id'] == override['id']
            resolved = svc.resolve_template(2)
            item = next(x for x in resolved
                        if x['attribute_code'] == 'paint_color')
            assert item['is_required'] is False
            assert item['row_id'] == override['id']

            # 基线升级只更新基线行，租户覆盖保持不动
            svc.upsert(
                {'item_group_id': 1, 'attribute_code': 'paint_color',
                 'is_required': True, 'display_order': 9},
                origin=ORIGIN_EXTENSION, source_package_code='acme.attr',
                source_package_version='2.0.0')
            baseline_after = ds.find_by_id(
                'item_group_attributes', baseline['id'])
            assert baseline_after['display_order'] == 9
            assert baseline_after['source_package_version'] == '2.0.0'
            override_after = ds.find_by_id(
                'item_group_attributes', override['id'])
            assert override_after['is_required'] in (False, 0)
            assert svc.list_for_group(1)[0]['id'] == override['id']
    finally:
        conn.close()


# --- P2 PG 兼容（批 53）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
