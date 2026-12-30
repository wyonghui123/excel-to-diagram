# -*- coding: utf-8 -*-
"""采购品类树服务与写保护拦截器（FR-P2-05 SC-R01~SC-R08）。"""
# ALLOW_RAW_SQL: vendor_categories / item_groups 只做删除引用校验的最小列桩。

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.core.exceptions import ValidationFailedError
from meta.services.supplier_category_guard_interceptor import (
    SupplierCategoryGuardInterceptor,
)
from meta.services.supplier_category_service import (
    ERROR_CODE_DUPLICATE,
    ERROR_CODE_IMMUTABLE,
    ERROR_CYCLE,
    ERROR_DEPTH_EXCEEDED,
    ERROR_HAS_CHILDREN,
    ERROR_IN_USE,
    ERROR_PARENT_INACTIVE,
    ERROR_PROTECTED_FIELD,
    SupplierCategoryError,
    SupplierCategoryService,
)
from meta.tests.shared import crm_p0_support
from meta.tests.shared.schema_subset import create_tables


def _new_ds():
    conn = crm_p0_support.new_connection()
    create_tables(conn, ['supplier_categories'], backend='sqlite')
    conn.executescript(
        'CREATE TABLE vendor_categories ('
        'id INTEGER PRIMARY KEY, supplier_category_id INTEGER);'
        'CREATE TABLE item_groups ('
        'id INTEGER PRIMARY KEY, supplier_category_id INTEGER);')
    return conn, crm_p0_support.SqliteDS(conn)


@pytest.fixture()
def env():
    conn, ds = _new_ds()
    yield conn, ds
    conn.close()


def _ctx(ds, action, params, old=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='supplier_category'),
        action=action,
        params=params,
        data_source=ds,
        old_data=old or {},
        object_id=params.get('id'),
    )


def _create_tree(svc, depth):
    """创建 depth 层链式品类，返回自顶向下的 id 列表。"""
    ids = []
    parent_id = None
    for index in range(depth):
        row = svc.create({
            'code': 'C%s' % index,
            'name': '品类%s' % index,
            'parent_id': parent_id,
        })
        ids.append(row['id'])
        parent_id = row['id']
    return ids


def test_create_root_and_child_path(env):
    _, ds = env
    svc = SupplierCategoryService(ds)

    root = svc.create({'code': 'RAW', 'name': '原材料'})
    child = svc.create({'code': 'STEEL', 'name': '钢材', 'parent_id': root['id']})
    grandchild = svc.create({
        'code': 'PLATE', 'name': '板材', 'parent_id': child['id']})

    assert root['path'] == 'RAW'
    assert child['path'] == 'RAW/STEEL'
    assert grandchild['path'] == 'RAW/STEEL/PLATE'
    assert grandchild['category_type'] == 'direct'
    assert grandchild['status'] == 'active'
    assert grandchild['is_temporary_vendor_allowed'] == 1


def test_create_rejects_duplicate_code(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    svc.create({'code': 'RAW', 'name': '原材料'})

    with pytest.raises(SupplierCategoryError) as error:
        svc.create({'code': 'RAW', 'name': '重复'})
    assert error.value.code == ERROR_CODE_DUPLICATE


def test_update_rejects_code_and_status_change(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    root = svc.create({'code': 'RAW', 'name': '原材料'})

    with pytest.raises(SupplierCategoryError) as error:
        svc.update(root['id'], {'code': 'OTHER'})
    assert error.value.code == ERROR_CODE_IMMUTABLE

    with pytest.raises(SupplierCategoryError) as error:
        svc.update(root['id'], {'status': 'inactive'})
    assert error.value.code == ERROR_PROTECTED_FIELD

    updated = svc.update(root['id'], {'name': '原材料（改）'})
    assert updated['name'] == '原材料（改）'


def test_move_rebuilds_descendant_paths(env):
    _, ds = env
    svc = SupplierCategoryService(ds)

    root_a = svc.create({'code': 'A', 'name': 'A'})
    root_b = svc.create({'code': 'B', 'name': 'B'})
    node = svc.create({'code': 'X', 'name': 'X', 'parent_id': root_a['id']})
    leaf = svc.create({'code': 'Y', 'name': 'Y', 'parent_id': node['id']})

    svc.move(node['id'], root_b['id'])

    assert svc.get(node['id'])['path'] == 'B/X'
    assert svc.get(leaf['id'])['path'] == 'B/X/Y'


def test_move_rejects_cycle(env):
    _, ds = env
    svc = SupplierCategoryService(ds)

    root = svc.create({'code': 'A', 'name': 'A'})
    child = svc.create({'code': 'B', 'name': 'B', 'parent_id': root['id']})

    with pytest.raises(SupplierCategoryError) as error:
        svc.move(root['id'], child['id'])
    assert error.value.code == ERROR_CYCLE

    with pytest.raises(SupplierCategoryError) as error:
        svc.move(root['id'], root['id'])
    assert error.value.code == ERROR_CYCLE


def test_depth_limit(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    ids = _create_tree(svc, 4)

    with pytest.raises(SupplierCategoryError) as error:
        svc.create({'code': 'DEEP', 'name': '超深', 'parent_id': ids[-1]})
    assert error.value.code == ERROR_DEPTH_EXCEEDED


def test_parent_must_be_active(env):
    _, ds = env
    svc = SupplierCategoryService(ds)

    root = svc.create({'code': 'A', 'name': 'A'})
    svc.deactivate(root['id'])

    with pytest.raises(SupplierCategoryError) as error:
        svc.create({'code': 'B', 'name': 'B', 'parent_id': root['id']})
    assert error.value.code == ERROR_PARENT_INACTIVE


def test_deactivate_rejects_active_children(env):
    _, ds = env
    svc = SupplierCategoryService(ds)

    root = svc.create({'code': 'A', 'name': 'A'})
    svc.create({'code': 'B', 'name': 'B', 'parent_id': root['id']})

    with pytest.raises(SupplierCategoryError) as error:
        svc.deactivate(root['id'])
    assert error.value.code == ERROR_HAS_CHILDREN


def test_activate_and_deactivate_round_trip(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    root = svc.create({'code': 'A', 'name': 'A'})

    assert svc.deactivate(root['id'])['status'] == 'inactive'
    assert svc.activate(root['id'])['status'] == 'active'


def test_delete_rejects_children_and_references(env):
    conn, ds = env
    svc = SupplierCategoryService(ds)

    root = svc.create({'code': 'A', 'name': 'A'})
    child = svc.create({'code': 'B', 'name': 'B', 'parent_id': root['id']})
    leaf = svc.create({'code': 'C', 'name': 'C'})

    with pytest.raises(SupplierCategoryError) as error:
        svc.delete(root['id'])
    assert error.value.code == ERROR_HAS_CHILDREN

    svc.delete(child['id'])  # 叶子可删
    conn.execute(
        'INSERT INTO vendor_categories (supplier_category_id) VALUES (?)',
        (leaf['id'],))

    with pytest.raises(SupplierCategoryError) as error:
        svc.delete(leaf['id'])
    assert error.value.code == ERROR_IN_USE

    # 子节点删除后根节点可正常删除
    assert svc.delete(root['id']) is True


def test_guard_blocks_protected_fields(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    root = svc.create({'code': 'A', 'name': 'A'})
    guard = SupplierCategoryGuardInterceptor()

    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_update',
            {'id': root['id'], 'status': 'inactive'}, old=root))
    assert error.value.details[0]['rule'] == ERROR_PROTECTED_FIELD

    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_update',
            {'id': root['id'], 'code': 'OTHER'}, old=root))
    assert error.value.details[0]['rule'] == ERROR_CODE_IMMUTABLE


def test_guard_after_action_rebuilds_subtree(env):
    _, ds = env
    svc = SupplierCategoryService(ds)
    guard = SupplierCategoryGuardInterceptor()

    root_a = svc.create({'code': 'A', 'name': 'A'})
    root_b = svc.create({'code': 'B', 'name': 'B'})
    node = svc.create({'code': 'X', 'name': 'X', 'parent_id': root_a['id']})
    leaf = svc.create({'code': 'Y', 'name': 'Y', 'parent_id': node['id']})

    # 模拟通用 CRUD 已把当前行落库（只改 parent_id，path 由派生钩子写为 B/X）
    ds.execute(
        'UPDATE supplier_categories SET parent_id = ?, path = ? WHERE id = ?',
        [root_b['id'], 'B/X', node['id']])

    guard.after_action(_ctx(
        ds, 'crud_update',
        {'id': node['id'], 'parent_id': root_b['id']},
        old={'id': node['id'], 'parent_id': root_a['id']}))

    assert svc.get(leaf['id'])['path'] == 'B/X/Y'