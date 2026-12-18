# -*- coding: utf-8 -*-
"""AssociationEngine 真实 SQL 主链路场景测试（m2m / reference / composition）。

业务场景（对齐 ``/api/v2/bo/<object_type>/associations`` 系列端点的实际语义）：

  S1 m2m 写入：分配落中间表、重复分配幂等、associate 带元数据默认值、
     取消分配/解除关联真的删行、源或目标不存在时报错
  S2 m2m 查询：join 目标表、按字段过滤 / 文本搜索 / 排序 / 分页、count
  S3 reverse_many_to_many：从目标侧反查源对象（含搜索过滤）
  S4 reference：分配回写源表 FK、取消清空 FK、FK 必填时**拒绝**取消（数据不丢）、
     按 FK 查目标、count
  S5 composition：查子对象（过滤 / 搜索 / 分页）、count、把已存在的子行改挂到新父对象
  S6 基数约束：max_cardinality=1 且 allow_reassign → 清旧值后重新分配；
     不允许重新分配 → 拒绝且不改库

数据源是**真实内存 sqlite**（建表与造数在 ``meta/tests/association_engine_doubles.py``，
避免本文件因 raw SQL 被 conftest 整文件 skip）；元数据用 SimpleNamespace 替身，
只覆盖引擎真正读取的属性（id / name / table_name / display_name_field / fields /
associations / get_field）。
"""
import types

import pytest

from meta.core.action_context import ActionContext
from meta.core.association_engine import AssociationEngine
from meta.core.models import registry as meta_registry
from meta.core.tenant_context import tenant_scope
from meta.tests import association_engine_doubles as doubles

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield


# ──────────────── 元数据替身 ────────────────

def _field(field_id, field_type='string', required=False, mandatory=False,
           computed=False, computation=None):
    """最小 MetaField：只提供引擎/校验器读取的属性。"""
    return types.SimpleNamespace(
        id=field_id,
        name=field_id,
        db_column=field_id,
        field_type=field_type,
        required=required,
        computed=computed,
        computation=computation or {},
        storage=None,
        semantics=types.SimpleNamespace(
            mandatory=mandatory, business_key=False, display_name=False),
        value_help=None,
        ui=None,
    )


def _meta(object_id, display_name, table, fields, associations,
          display_field='name'):
    return types.SimpleNamespace(
        id=object_id,
        name=display_name,
        table_name=table,
        display_name_field=display_field,
        fields=fields,
        associations=associations,
        get_field=lambda fid: next((f for f in fields if f.id == fid), None),
    )


ROLES = {
    'name': 'roles', 'type': 'many_to_many', 'through': 'order_roles',
    'source_key': 'order_id', 'target_key': 'role_id', 'target_entity': 'sys_role',
}

#: 中间表带元数据列时，associate 应写入 default
ROLES_WITH_META = dict(
    ROLES, name='roles_with_meta',
    metadata_fields=[{'id': 'sort_order', 'default': 9}],
)

#: 基数 1 的多对多：订单 1 已有 2 个角色，分配第 3 个必须被拒
SINGLE_ROLE = dict(ROLES, name='single_role', max_cardinality=1)

LINES = {
    'name': 'lines', 'type': 'composition',
    'source_key': 'order_id', 'target_entity': 'order_line',
}

OWNER = {
    'name': 'owner', 'type': 'reference',
    'source_key': 'role_id', 'target_entity': 'sys_role',
}

#: 基数 1 + allow_reassign：分配新 owner 时先清空旧 FK
REASSIGNABLE_OWNER = dict(OWNER, name='primary_owner', max_cardinality=1,
                          allow_reassign=True)

ORDERS = {
    'name': 'orders', 'type': 'reverse_many_to_many', 'through': 'order_roles',
    'source_key': 'role_id', 'target_key': 'order_id',
    'target_entity': 'biz_order',
}

#: 声明了关联但缺 through/source_key/target_key：查询应返回空而不是报错
BROKEN_ROLES = {
    'name': 'roles_broken', 'type': 'many_to_many', 'target_entity': 'sys_role',
}

#: 中间表不存在：写入必须报错而不是静默成功
GHOST_ROLES = dict(
    ROLES, name='ghost_roles', through='ghost_through')


def _assoc(**kwargs):
    """association 元数据替身（对象形态，computed count 的查找需要属性访问）。"""
    defaults = dict(through=None, source_key=None, target_key=None,
                    target_entity=None, foreign_key_field=None,
                    target_table=None, metadata_fields=None)
    defaults.update(kwargs)
    return types.SimpleNamespace(**defaults)


@pytest.fixture
def metas(monkeypatch):
    """把 registry.get 换成场景元数据表（同一个 registry 单例，引擎/校验器共享）。"""
    table = {
        'biz_order': _meta(
            'biz_order', '订单', 'biz_orders',
            [_field('code'), _field('name'), _field('role_id', 'integer')],
            {'roles': dict(ROLES), 'roles_with_meta': dict(ROLES_WITH_META),
             'single_role': dict(SINGLE_ROLE), 'lines': dict(LINES),
             'owner': dict(OWNER), 'primary_owner': dict(REASSIGNABLE_OWNER),
             'roles_broken': dict(BROKEN_ROLES), 'ghost_roles': dict(GHOST_ROLES)}),
        # 同一张物理表，但 role_id 声明为必填：用于 unassign 的前置校验
        'biz_order_strict': _meta(
            'biz_order_strict', '订单', 'biz_orders',
            [_field('code'), _field('name'),
             _field('role_id', 'integer', required=True)],
            {'owner': dict(OWNER)}),
        # 对象形态的 associations：computed count（menus_count）需要属性访问
        'sys_role': _meta(
            'sys_role', '角色', 'sys_roles',
            [_field('code'), _field('name'), _field('created_at', 'date'),
             _field('menus_count', 'integer', computed=True)],
            [_assoc(name='orders', type='reverse_many_to_many',
                    through='order_roles', source_key='role_id',
                    target_key='order_id', target_entity='biz_order'),
             _assoc(name='menus', type='many_to_many', through='role_menus',
                    source_key='role_id', target_key='menu_id',
                    target_entity='sys_menu')]),
        'order_line': _meta(
            'order_line', '订单行', 'order_lines',
            [_field('line_no', 'integer'), _field('amount', 'float'),
             _field('memo')],
            {}),
    }
    monkeypatch.setattr(meta_registry, 'get', lambda oid: table.get(oid))
    return table


@pytest.fixture
def db():
    return doubles.association_db()


@pytest.fixture
def engine():
    return AssociationEngine()


def _ctx(metas, object_type, params, ds, action='query'):
    return ActionContext(
        meta_object=metas[object_type], action=action, params=params,
        data_source=ds)


def _write(metas, engine, entry, object_type, ds, **params):
    return getattr(engine, entry)(
        _ctx(metas, object_type, params, ds, action=entry))


# ──────────────── S1 m2m 写入 ────────────────

def test_m2m_assign_inserts_through_row(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='roles', src_id=2,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is True
    assert result.message == '分配成功'
    assert doubles.role_ids(db, 2) == [10, 12]


def test_m2m_assign_duplicate_is_idempotent(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='roles', src_id=1,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is True
    assert result.message == '已关联，无需重复操作'
    assert doubles.through_count(db) == 3


def test_m2m_associate_writes_metadata_default(metas, db, engine):
    result = _write(metas, engine, 'associate', 'biz_order', db,
                    association_name='roles_with_meta', src_id=2,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is True
    assert '管理员' in result.message          # 目标显示名（display_name_field=name）
    assert doubles.role_sort_order(db, 2, 10) == 9


def test_m2m_associate_reports_already_linked(metas, db, engine):
    result = _write(metas, engine, 'associate', 'biz_order', db,
                    association_name='roles', src_id=1,
                    tgt_type='sys_role', tgt_id=11)

    assert result.success is True
    assert result.message == '关联已存在'
    assert doubles.through_count(db) == 3


def test_m2m_unassign_deletes_through_row(metas, db, engine):
    result = _write(metas, engine, 'unassign', 'biz_order', db,
                    association_name='roles', src_id=1,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is True
    assert result.message == '取消分配成功'
    assert doubles.role_ids(db, 1) == [11]


def test_m2m_dissociate_reports_target_display(metas, db, engine):
    result = _write(metas, engine, 'dissociate', 'biz_order', db,
                    association_name='roles', src_id=1,
                    tgt_type='sys_role', tgt_id=11)

    assert result.success is True
    assert '审核员' in result.message
    assert doubles.role_ids(db, 1) == [10]


def test_m2m_assign_rejects_missing_target(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='roles', src_id=1,
                    tgt_type='sys_role', tgt_id=999)

    assert result.success is False
    assert result.message == '目标角色不存在'
    assert doubles.through_count(db) == 3


def test_m2m_assign_rejects_missing_source(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='roles', src_id=999,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is False
    assert result.message == '源订单不存在'
    assert doubles.through_count(db) == 3


def test_m2m_count_uses_through_rows(metas, db, engine):
    result = engine.count(_ctx(metas, 'biz_order',
                               {'association_name': 'roles', 'src_id': 1}, db))

    assert result.data == {'count': 2}


# ──────────────── S2 m2m 查询 ────────────────

def _query(metas, db, engine, object_type, **params):
    return engine.query_associations(
        _ctx(metas, object_type, params, db))


def test_query_m2m_joins_target_rows(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='roles', src_id=1)

    assert result.success is True
    assert result.data['total'] == 2
    # 默认 ORDER BY id DESC → 先 11 后 10
    assert [r['id'] for r in result.data['items']] == [11, 10]
    assert {'id', 'code', 'name'} <= set(result.data['items'][0])


def test_query_m2m_filters_by_field(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'code': 'auditor'})

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [11]


def test_query_m2m_searches_text_fields(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, search='管理')

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [10]


def test_query_m2m_orders_by_declared_field(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, ordering='name')

    names = [r['name'] for r in result.data['items']]
    assert names == sorted(['管理员', '审核员'])


def test_query_m2m_paginates(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, page=2, page_size=1)

    assert result.data['total'] == 2
    assert result.data['page'] == 2
    assert len(result.data['items']) == 1


def test_query_m2m_empty_when_source_has_no_rows(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='roles', src_id=99)

    assert result.success is True
    assert result.data['items'] == []
    assert result.data['total'] == 0


# ──────────────── S3 reverse_many_to_many ────────────────

def test_query_reverse_m2m_from_target_side(metas, db, engine):
    result = _query(metas, db, engine, 'sys_role',
                    association_name='orders', src_id=10)

    assert result.success is True
    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [1]
    assert result.data['items'][0]['code'] == 'ORD-1'


def test_query_reverse_m2m_applies_search(metas, db, engine):
    result = _query(metas, db, engine, 'sys_role', association_name='orders',
                    src_id=12, search='订单B')

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [2]


# ──────────────── S4 reference ────────────────

def test_reference_assign_writes_source_fk(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='owner', src_id=2,
                    tgt_type='sys_role', tgt_id=11)

    assert result.success is True
    assert result.message == '分配成功'
    assert doubles.order_role_fk(db, 2) == 11


def test_reference_unassign_clears_source_fk(metas, db, engine):
    result = _write(metas, engine, 'unassign', 'biz_order', db,
                    association_name='owner', src_id=1, tgt_type='sys_role')

    assert result.success is True
    assert result.message == '取消分配成功'
    assert doubles.order_role_fk(db, 1) is None


def test_reference_unassign_blocked_when_fk_required(metas, db, engine):
    result = _write(metas, engine, 'unassign', 'biz_order_strict', db,
                    association_name='owner', src_id=1, tgt_type='sys_role')

    assert result.success is False
    assert result.message and result.errors
    # 关键：被拒时不能把已有 FK 清空
    assert doubles.order_role_fk(db, 1) == 10


def test_reference_query_returns_target_row(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='owner', src_id=1)

    assert result.data['total'] == 1
    assert result.data['items'][0]['id'] == 10


def test_reference_query_empty_when_fk_is_null(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='owner', src_id=2)

    assert result.data['items'] == []
    assert result.data['total'] == 0


def test_reference_count_reflects_fk_presence(metas, db, engine):
    assert engine.count(_ctx(metas, 'biz_order',
                             {'association_name': 'owner', 'src_id': 1}, db)
                        ).data == {'count': 1}
    assert engine.count(_ctx(metas, 'biz_order',
                             {'association_name': 'owner', 'src_id': 2}, db)
                        ).data == {'count': 0}


# ──────────────── S5 composition ────────────────

def test_composition_query_returns_children(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='lines', src_id=1)

    assert result.success is True
    assert result.data['total'] == 2
    assert [r['line_no'] for r in result.data['items']] == [2, 1]


def test_composition_query_filters_children(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='lines',
                    src_id=1, filters={'line_no': 2})

    assert result.data['total'] == 1
    assert result.data['items'][0]['id'] == 2


def test_composition_query_searches_children(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='lines',
                    src_id=1, search='赠品')

    assert result.data['total'] == 1
    assert result.data['items'][0]['memo'] == '赠品'


def test_composition_count_counts_children(metas, db, engine):
    result = engine.count(_ctx(metas, 'biz_order',
                               {'association_name': 'lines', 'src_id': 1}, db))

    assert result.data == {'count': 2}


def test_composition_assign_moves_child_to_new_parent(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='lines', src_id=1,
                    tgt_type='order_line', tgt_id=3)

    assert result.success is True
    assert doubles.line_owner(db, 3) == 1


# ──────────────── S6 基数约束 ────────────────

def test_cardinality_one_reassigns_when_allowed(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='primary_owner', src_id=1,
                    tgt_type='sys_role', tgt_id=12)

    assert result.success is True
    assert doubles.order_role_fk(db, 1) == 12


def test_cardinality_one_blocks_assignment_when_not_allowed(metas, db, engine):
    result = _write(metas, engine, 'assign', 'biz_order', db,
                    association_name='single_role', src_id=1,
                    tgt_type='sys_role', tgt_id=12)

    assert result.success is False
    assert result.message
    assert doubles.role_ids(db, 1) == [10, 11]


# ──────────────── S7 过滤 / 排序编译（含 computed count） ────────────────

def test_query_m2m_filters_with_in_list(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'code__in': 'admin,auditor'})

    assert result.data['total'] == 2
    assert {r['id'] for r in result.data['items']} == {10, 11}


def test_query_m2m_filters_with_like_and_gte(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'name__like': '%管理%', 'id__gte': 10})

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [10]


def test_query_m2m_filters_with_lte(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'id__lte': 10})

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [10]


def test_query_m2m_filters_with_date_range(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'created_at_start': '2026-03-01',
                                       'created_at_end': '2026-12-31'})

    # 角色 10 建于 2026-01-05（被排除），角色 11 建于 2026-03-10
    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [11]


def test_query_m2m_filters_by_computed_count(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'menus_count__gte': 2})

    # role_menus：角色 10 有 2 个菜单、11 有 0 个
    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [10]


def test_query_m2m_orders_by_computed_count(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, ordering='menus_count')

    assert [r['id'] for r in result.data['items']] == [11, 10]
    assert [r['menus_count'] for r in result.data['items']] == [0, 2]


def test_query_m2m_skips_reserved_filter_keys(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, filters={'page': 1, 'keyword': 'x',
                                       'code': 'admin'})

    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [10]


def test_query_m2m_ordering_falls_back_for_virtual_audit_field(metas, db, engine):
    # "-updated_at:1"：先剥 Element Plus 的 ":1" 列索引，再因无物理列回退 id DESC
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, ordering='-updated_at:1')

    assert [r['id'] for r in result.data['items']] == [11, 10]


def test_query_m2m_drops_unsafe_ordering(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='roles',
                    src_id=1, ordering='name; DROP TABLE sys_roles')

    assert [r['id'] for r in result.data['items']] == [11, 10]
    # 表还在：同一数据源再查一次仍然能算出 count
    assert engine.count(_ctx(metas, 'biz_order',
                             {'association_name': 'roles', 'src_id': 1}, db)
                        ).data == {'count': 2}


def test_query_m2m_empty_when_metadata_incomplete(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='roles_broken', src_id=1)

    assert result.success is True
    assert result.data == []


def test_m2m_associate_reports_sql_failure(metas, db, engine):
    result = _write(metas, engine, 'associate', 'biz_order', db,
                    association_name='ghost_roles', src_id=1,
                    tgt_type='sys_role', tgt_id=10)

    assert result.success is False
    assert 'ghost_through' in result.message


# ──────────────── S8 reference 的内存过滤 / 搜索 / 排序 ────────────────

def test_reference_query_post_filters_and_search(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='owner',
                    src_id=1, search='管理',
                    filters={'code__in': 'admin,viewer',
                             'name__like': '%管理%'})

    assert result.data['total'] == 1
    assert result.data['items'][0]['id'] == 10


def test_reference_query_post_filter_excludes(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='owner',
                    src_id=1, filters={'code': 'viewer'})

    assert result.data['items'] == []
    assert result.data['total'] == 0


def test_reference_query_post_filter_date_range_and_ordering(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='owner',
                    src_id=1, ordering='-name',
                    filters={'created_at_start': '2026-01-01',
                             'created_at_end': '2026-12-31'})
    assert result.data['total'] == 1
    assert result.data['items'][0]['id'] == 10

    # 单边 _start：角色 10 建于 2026-01-05
    later = _query(metas, db, engine, 'biz_order', association_name='owner',
                   src_id=1, filters={'created_at_start': '2026-06-01'})
    assert later.data['total'] == 0


def test_reference_query_ignores_empty_filter_value(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order', association_name='owner',
                    src_id=1, filters={'code': ''})

    assert result.data['total'] == 1


def test_reference_query_empty_when_source_missing(metas, db, engine):
    result = _query(metas, db, engine, 'biz_order',
                    association_name='owner', src_id=99)

    assert result.data['items'] == []
    assert result.data['total'] == 0


# ──────────────── S9 批量查询（一屏多行） ────────────────

def _batch(metas, db, engine, object_type, **params):
    return engine.batch_query_associations(
        _ctx(metas, object_type, params, db))


def test_batch_query_m2m_returns_items_and_counts(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='roles', source_ids=[1, 2])

    assert result.success is True
    assert result.data['counts'] == {1: 2, 2: 1}
    assert result.data['total'] == 3
    assert [r['id'] for r in result.data['items']] == [10, 11, 12]


def test_batch_query_m2m_applies_search(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='roles', source_ids=[1], search='审核')

    assert result.data['counts'] == {1: 2}
    assert result.data['total'] == 1
    assert [r['id'] for r in result.data['items']] == [11]


def test_batch_query_m2m_empty_when_no_target_rows(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='roles', source_ids=[99])

    assert result.data == {'items': [], 'total': 0, 'counts': {}}


def test_batch_query_m2m_incomplete_metadata_returns_empty(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='roles_broken', source_ids=[1])

    assert result.data == {'items': [], 'total': 0, 'counts': {}}


def test_batch_query_composition_counts_children(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='lines', source_ids=[1, 2])

    assert result.data['counts'] == {1: 2, 2: 1}
    assert result.data['total'] == 3
    assert result.data['page'] == 1


def test_batch_query_reverse_m2m_from_targets(metas, db, engine):
    result = _batch(metas, db, engine, 'sys_role',
                    association_name='orders', source_ids=[10, 12])

    assert result.data['counts'] == {10: 1, 12: 1}
    assert result.data['total'] == 2
    assert [r['id'] for r in result.data['items']] == [1, 2]


def test_batch_query_without_source_ids_returns_empty(metas, db, engine):
    result = _batch(metas, db, engine, 'biz_order',
                    association_name='roles', source_ids=[])

    assert result.data == {'items': [], 'total': 0, 'counts': {}}
