# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: v135 迁移测试的 menus 建表 DDL 经 new_compat_conn 翻译。
"""维度层级数据范围测试（org / territory 同构维度激活与子树展开）

合并自 test_p4_org_dimension_activation.py（28 例）
      + test_territory_data_scope.py（28 例, 含 v135 迁移 5 例）:
两侧共享的「子树展开原语 / 引擎自动展开 / runtime 角色范围」按维度参数化，
同一份实现代码只保留一份；维度专属断言（loader 激活配置、承载面数据条件、
org 无权限泄露、territory hub/迁移）原样保留。

删除的真重复（2 例）:
  - test_business_dimension_passthrough（两文件断言与维度无关，完全同义）
  - test_empty_passthrough（同上）

依据: docs/superpowers/specs/2026-10-26-sales-territory-design.md
      docs/superpowers/specs/... F1 治理分域 §7.1（P4-Org-01）

【测试数据】
DDL/DML 集中在 factories/ helper（conftest raw-SQL 白名单豁免）:
- orgs 树: seed_org_tree（1→2→3 / 1→4→5 + 防环环 101↔104）
- territories 树: seed_territory_tree（1→2→3 / 1→4 + 防环环 201↔202）
"""
import os
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
))
sys.path.insert(0, _PROJECT_ROOT)

from meta.tests.factories._dimension_scope_engine_helpers import (  # noqa: E402
    make_dim_scope_engine_ds,
    seed_org_tree,
    seed_territory_tree,
)
from meta.tests.factories._spec20_bizkey_helpers import add_scope  # noqa: E402
from meta.tests.factories._pricing_w1_helpers import seed_row  # noqa: E402

pytestmark = pytest.mark.unit

ALL_ORG_IDS = {1, 2, 3, 4, 5, 101, 102, 103, 104}
ALL_TERRITORY_IDS = {1, 2, 3, 4, 201, 202, 203}

_META_SCHEMA_DIR = Path(_PROJECT_ROOT) / 'meta' / 'schemas'


def _loader():
    from meta.core.dimension_object_mapping_loader import (
        get_dimension_object_mapping_loader,
    )
    return get_dimension_object_mapping_loader()


@pytest.fixture
def org_ds():
    """临时 SQLite (scope/menus/orgs 表) + org 树种子"""
    g = make_dim_scope_engine_ds()
    ds = next(g)
    seed_org_tree(ds)
    yield ds


@pytest.fixture
def territory_ds():
    """临时 SQLite (scope/menus/territories 表) + 区域树种子"""
    g = make_dim_scope_engine_ds()
    ds = next(g)
    seed_territory_tree(ds)
    yield ds


@pytest.fixture
def loader_mutation():
    """临时改写 loader 单例缓存配置 (测试后还原)

    用途: 模拟步 2 的 org→BO binding 登记 / 构造 value_table 缺失场景。
    """
    loader = _loader()
    loader.is_loaded()  # 确保缓存已加载
    saved = {}

    def mutate(code, **changes):
        m = loader._config['mappings'][code]
        for k, v in changes.items():
            saved.setdefault((code, k), (k in m, m.get(k)))
            m[k] = v
        return m

    yield mutate

    for (code, k), (existed, old) in saved.items():
        m = loader._config['mappings'][code]
        if existed:
            m[k] = old
        else:
            m.pop(k, None)


# 同构维度参数：表名 / 维度码 / 树期望值
TREE_SPECS = {
    'org': {
        'fixture': 'org_ds',
        'table': 'orgs',
        'dimension': 'org',
        'root': {1, 2, 3, 4, 5},
        'mid_cases': [([2], {2, 3}), ([4], {4, 5})],
        'cycle': ([101], {101, 102, 103, 104}),
        'multi': ([2, 4], {2, 3, 4, 5}),
        'all_ids': ALL_ORG_IDS,
    },
    'territory': {
        'fixture': 'territory_ds',
        'table': 'territories',
        'dimension': 'territory',
        'root': {1, 2, 3, 4},
        'mid_cases': [([2], {2, 3})],
        'cycle': ([201], {201, 202, 203}),
        'multi': ([2, 4], {2, 3, 4}),
        'all_ids': ALL_TERRITORY_IDS,
    },
}

_SPEC_PARAMS = list(TREE_SPECS.values())
_SPEC_IDS = list(TREE_SPECS)


# ────────────────────────────────────────
# 1. 维度激活: loader（两侧配置语义不同，分别锁定）
# ────────────────────────────────────────
class TestLoaderOrgActivation:
    def test_org_mapping_activated(self):
        """YAML 中 org 维度已激活 (generic + value_table=orgs + 步 2 承载面登记)"""
        m = _loader().get_mapping('org')
        assert m is not None
        assert m.get('dimension_type') == 'generic'
        assert m.get('value_table') == 'orgs'
        assert m.get('value_field') == 'id'
        # 步 2 (2026-10-05): 内部面 party_internal 已真实登记为 org 承载面
        applies_to = m.get('applies_to') or []
        assert {'bo': 'party_internal', 'field': 'org_id',
                'filter_type': 'direct'} in applies_to
        # 仅内部面登记: 写锚 party / 对外面 party_archive 不得出现
        assert {e.get('bo') for e in applies_to} == {'party_internal'}

    def test_flag_true_for_org(self):
        """is_filter_through_hierarchy('org') → True (P4-Org-01)"""
        loader = _loader()
        assert loader.is_filter_through_hierarchy('org') is True
        assert loader.get_value_table('org') == 'orgs'
        assert loader.get_value_field('org') == 'id'

    def test_flag_false_for_business_and_unknown(self):
        """business 维度 / 未知维度 → False (不误开子树展开)"""
        loader = _loader()
        for dim in ('product', 'version', 'domain', 'sub_domain'):
            assert loader.is_filter_through_hierarchy(dim) is False
        assert loader.is_filter_through_hierarchy('unknown_dimension_xyz') is False

    def test_org_priority(self):
        """org 优先级 50, 低于 product (数值越大越低)"""
        loader = _loader()
        assert loader.get_priority('org') == 50
        assert loader.get_priority('product') < loader.get_priority('org')


class TestLoaderTerritoryActivation:
    def test_territory_mapping_activated(self):
        """YAML 中 territory 维度已激活（generic + value_table + 两个承载面）"""
        m = _loader().get_mapping('territory')
        assert m is not None
        assert m.get('dimension_type') == 'generic'
        assert m.get('value_table') == 'territories'
        assert m.get('value_field') == 'id'
        assert m.get('filter_through_hierarchy') is True
        applies_to = m.get('applies_to') or []
        assert {'bo': 'sales_order', 'field': 'territory_id',
                'filter_type': 'fk'} in applies_to
        assert {'bo': 'territory_account_assignment', 'field': 'territory_id',
                'filter_type': 'fk'} in applies_to
        assert {e.get('bo') for e in applies_to} == {
            'sales_order', 'territory_account_assignment'}

    def test_flag_and_value_table(self):
        loader = _loader()
        assert loader.is_filter_through_hierarchy('territory') is True
        assert loader.get_value_table('territory') == 'territories'
        assert loader.get_value_field('territory') == 'id'

    def test_priority(self):
        """territory 优先级 60，低于 org（数值越大越低）"""
        loader = _loader()
        assert loader.get_priority('territory') == 60
        assert loader.get_priority('org') < loader.get_priority('territory')

    def test_binding_lookup(self):
        loader = _loader()
        assert loader.get_field_for_bo('territory', 'sales_order') == {
            'bo': 'sales_order', 'field': 'territory_id', 'filter_type': 'fk'}
        assert loader.get_field_for_bo('territory', 'customer_account') is None


# ────────────────────────────────────────
# 2. 原语: expand_generic_dimension_subtree
# ────────────────────────────────────────
@pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
class TestExpandGenericSubtreePrimitive:
    def _expand(self, ds, table, ids):
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        return expand_generic_dimension_subtree(ds, table, 'id', ids)

    def test_root_includes_whole_subtree(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        assert self._expand(ds, spec['table'], [1]) == spec['root']

    def test_middle_node_only_descendants(self, spec, request):
        """选中中间节点: 仅含子孙, 不含祖先/兄弟"""
        ds = request.getfixturevalue(spec['fixture'])
        for ids, expected in spec['mid_cases']:
            assert self._expand(ds, spec['table'], ids) == expected

    def test_cycle_terminates(self, spec, request):
        """自引用环: BFS 必须终止且环上节点全覆盖"""
        ds = request.getfixturevalue(spec['fixture'])
        ids, expected = spec['cycle']
        assert self._expand(ds, spec['table'], ids) == expected

    def test_multiple_roots_union(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        ids, expected = spec['multi']
        assert self._expand(ds, spec['table'], ids) == expected

    def test_missing_table_fail_closed(self, spec, request):
        """表不存在 → 仅返回根集合 (不放大范围)"""
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        ds = request.getfixturevalue(spec['fixture'])
        assert expand_generic_dimension_subtree(
            ds, 'no_such_table_xyz', 'id', [7]) == {7}

    def test_empty_input(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        assert self._expand(ds, spec['table'], []) == set()

# ────────────────────────────────────────
# 3. 引擎入口: 选中值自动含子孙
# ────────────────────────────────────────
class TestApplyGenericDimensionAutoExpand:
    def _engine(self, ds):
        from meta.services.permission_dimension_engine import (
            PermissionDimensionEngine,
        )
        return PermissionDimensionEngine(ds, ttl_seconds=300)

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_dimension_expands_subtree(self, spec, request):
        engine = self._engine(request.getfixturevalue(spec['fixture']))
        assert engine._apply_generic_dimension_auto_expand(
            spec['dimension'], [1]) == sorted(spec['root'])

    def test_business_dimension_passthrough(self, org_ds):
        """非层级维度透传（两文件同义合并）"""
        assert self._engine(org_ds)._apply_generic_dimension_auto_expand(
            'product', [1]) == [1]

    def test_unknown_dimension_passthrough(self, org_ds):
        assert self._engine(org_ds)._apply_generic_dimension_auto_expand(
            'unknown_xyz', [9]) == [9]

    def test_empty_passthrough(self, org_ds):
        """空输入透传（两文件同义合并）"""
        assert self._engine(org_ds)._apply_generic_dimension_auto_expand(
            'org', []) == []

    def test_missing_value_table_fail_closed(self, org_ds, loader_mutation):
        """value_table 指向不存在表 → 透传原值 (fail-closed)"""
        loader_mutation('org', value_table='no_such_table_xyz')
        assert self._engine(org_ds)._apply_generic_dimension_auto_expand(
            'org', [7]) == [7]


# ────────────────────────────────────────
# 3b. [P4-Org-02] 引擎三级合并映射公开入口 (org 等 generic 维度)
# ────────────────────────────────────────
class TestResourceTableMergedMap:
    """get_resource_table: /instances 与 /codes 支持 org 的支点"""

    def _engine(self, ds):
        from meta.services.permission_dimension_engine import (
            PermissionDimensionEngine,
        )
        return PermissionDimensionEngine(ds, ttl_seconds=300)

    def test_org_resolves_to_orgs(self, org_ds):
        """静态 map 无 org, 靠 YAML value_table 合并解析"""
        assert self._engine(org_ds).get_resource_table('org') == 'orgs'

    def test_business_dim_still_resolves(self, org_ds):
        assert self._engine(org_ds).get_resource_table('product') == 'products'

    def test_unknown_dim_returns_none(self, org_ds):
        assert self._engine(org_ds).get_resource_table('unknown_xyz') is None


# ────────────────────────────────────────
# 4. runtime: 角色范围展开（org / territory 同构）
# ────────────────────────────────────────
class TestRuntimeSubtreeExpansion:
    def _engine(self, ds):
        from meta.services.dimension_scope_engine import DimensionScopeEngine
        return DimensionScopeEngine(ds)

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_include_expands_subtree(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        engine = self._engine(ds)
        add_scope(ds, 1, spec['dimension'], [1])
        expanded, native, anchors, inherited, failed = \
            engine.expand_dimension_values_detail(1)
        assert expanded[spec['dimension']] == spec['root']
        assert native[spec['dimension']] == {1}  # 原生选中值保持 (子树进 expanded)
        assert anchors == {} and inherited == {} and failed == {}

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_include_middle_node(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        engine = self._engine(ds)
        add_scope(ds, 1, spec['dimension'], [2])
        expanded, _, _, _, _ = engine.expand_dimension_values_detail(1)
        assert expanded[spec['dimension']] == {2, 3}

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_inherit_children_off_no_expand(self, spec, request):
        """inherit_children=0 → 不展开子树 (仅原生选中值)"""
        ds = request.getfixturevalue(spec['fixture'])
        engine = self._engine(ds)
        add_scope(ds, 1, spec['dimension'], [1], inherit=0)
        assert engine.expand_dimension_values(1)[spec['dimension']] == {1}

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_scope_mode_all(self, spec, request):
        """scope_mode='all' → 全量维度值 (generic 回落 value_table)"""
        ds = request.getfixturevalue(spec['fixture'])
        engine = self._engine(ds)
        add_scope(ds, 1, spec['dimension'], [], mode='all')
        assert engine.expand_dimension_values(1)[spec['dimension']] == spec['all_ids']

    @pytest.mark.parametrize('spec', _SPEC_PARAMS, ids=_SPEC_IDS)
    def test_get_all_dimension_ids_fallback(self, spec, request):
        ds = request.getfixturevalue(spec['fixture'])
        assert self._engine(ds)._get_all_dimension_ids(
            spec['dimension']) == spec['all_ids']

    def test_get_all_dimension_ids_unknown_empty(self, org_ds):
        assert self._engine(org_ds)._get_all_dimension_ids('unknown_xyz') == set()


# ────────────────────────────────────────
# 5a. 数据条件: 模拟步 2 party_internal direct binding
# ────────────────────────────────────────
class TestDeriveDataConditionsOrgBinding:
    def test_org_direct_binding_generates_subtree_sql(self, org_ds):
        """步 2 登记 party_internal.org_id 承载 org 维度后:
        选中 org=1 → SQL 条件 org_id IN (1,2,3,4,5)"""
        import unittest.mock as mock
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(org_ds)
        add_scope(org_ds, 1, 'org', [1])

        with mock.patch.object(engine, '_get_all_resource_types',
                               return_value=['party_internal']):
            conditions = engine.derive_data_conditions(1)

        assert conditions.get('party_internal') == 'org_id IN (1,2,3,4,5)'

    def test_org_binding_absent_no_condition(self, org_ds):
        """未登记 binding 的 BO 不受 org 维度影响 (写锚 party / 对外面 party_archive)"""
        import unittest.mock as mock
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(org_ds)
        add_scope(org_ds, 1, 'org', [1])

        with mock.patch.object(engine, '_get_all_resource_types',
                               return_value=['party', 'party_archive']):
            conditions = engine.derive_data_conditions(1)

        assert 'party' not in conditions
        assert 'party_archive' not in conditions


# ────────────────────────────────────────
# 5b. 数据条件: 承载面登记后生成区域过滤 SQL
# ────────────────────────────────────────
class TestDeriveDataConditionsTerritoryBinding:
    def test_sales_order_condition_uses_subtree(self, territory_ds):
        """角色配区域=1 → 订单按快照列 territory_id 过滤到 1 的子树"""
        import unittest.mock as mock
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(territory_ds)
        add_scope(territory_ds, 1, 'territory', [1])

        with mock.patch.object(engine, '_get_all_resource_types',
                               return_value=['sales_order',
                                             'territory_account_assignment',
                                             'customer_account']):
            conditions = engine.derive_data_conditions(1)

        assert conditions.get('sales_order') == 'territory_id IN (1,2,3,4)'
        assert conditions.get('territory_account_assignment') == \
            'territory_id IN (1,2,3,4)'
        # 未登记承载面的 BO 不受区域维度影响
        assert 'customer_account' not in conditions

    def test_inherit_children_off_single_value(self, territory_ds):
        """inherit_children=0 → 单值等值条件，不含子孙"""
        import unittest.mock as mock
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(territory_ds)
        add_scope(territory_ds, 1, 'territory', [1], inherit=0)

        with mock.patch.object(engine, '_get_all_resource_types',
                               return_value=['sales_order']):
            conditions = engine.derive_data_conditions(1)

        assert conditions.get('sales_order') == 'territory_id = 1'

    def test_no_scope_no_condition(self, territory_ds):
        """角色未配区域 → 不注入区域条件（默认看全部）"""
        import unittest.mock as mock
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(territory_ds)
        add_scope(territory_ds, 1, 'product', [1])

        with mock.patch.object(engine, '_get_all_resource_types',
                               return_value=['sales_order']):
            conditions = engine.derive_data_conditions(1)

        assert 'sales_order' not in conditions

    def test_org_and_territory_same_role_and(self, territory_ds):
        """跨维度护栏（D-TER-3）：同角色内 org + territory 命中同一 BO 取 AND

        生产映射中 org 只绑 party_internal、territory 只绑 sales_order，两套承载面
        不相交；此处用测试桩给 org 注入 sales_order 绑定，锁定引擎的跨维度 AND
        语义，防止后续 org 纳入管理维度时被无意改成 OR。
        """
        import unittest.mock as mock
        from meta.core.dimension_object_mapping_loader import (
            get_dimension_object_mapping_loader,
        )
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        seed_org_tree(territory_ds)
        engine = DimensionScopeEngine(territory_ds)
        add_scope(territory_ds, 1, 'org', [1])
        add_scope(territory_ds, 1, 'territory', [1])

        loader = get_dimension_object_mapping_loader()
        real_get_bindings = loader.get_bindings_for_bo

        def stub_bindings(dim_code, bo_id):
            if dim_code == 'org' and bo_id == 'sales_order':
                return [{'bo': 'sales_order', 'field': 'org_id',
                         'filter_type': 'fk'}]
            return real_get_bindings(dim_code, bo_id)

        with mock.patch.object(loader, 'get_bindings_for_bo',
                               side_effect=stub_bindings), \
                mock.patch.object(engine, '_get_all_resource_types',
                                  return_value=['sales_order']):
            conditions = engine.derive_data_conditions(1)

        parts = set(conditions.get('sales_order', '').split(' AND '))
        assert parts == {'org_id IN (1,2,3,4,5)',
                         'territory_id IN (1,2,3,4)'}


# ────────────────────────────────────────
# 6. P4-Org-01 验收核对: 无菜单/功能权限泄露
# ────────────────────────────────────────
class TestNoFunctionalPermissionLeak:
    def test_org_only_scope_no_menus_no_permissions(self, org_ds):
        """org-only scope + 空菜单 → 推荐菜单/功能权限均为空"""
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(org_ds)
        add_scope(org_ds, 1, 'org', [1])

        assert engine.derive_recommended_menus(1) == []
        assert engine.derive_permissions(1) == []

    def test_org_subtree_expanded_but_no_permissions(self, org_ds):
        """反向对照: org 子树确实展开 (数据范围生效), 但不派生功能权限"""
        from meta.services.dimension_scope_engine import DimensionScopeEngine

        engine = DimensionScopeEngine(org_ds)
        add_scope(org_ds, 1, 'org', [1])

        expanded = engine.expand_dimension_values(1)
        assert expanded['org'] == {1, 2, 3, 4, 5}
        assert engine.derive_permissions(1) == []


# ────────────────────────────────────────
# 7. territory hub 声明 + 迁移 v135
# ────────────────────────────────────────
def test_hub_declaration_enables_left_tree_right_table():
    """territory.yaml 的 hub 声明：左树 = 区域自引用层级，右表 = 区域列表"""
    import yaml

    with open(_META_SCHEMA_DIR / 'territory.yaml', encoding='utf-8') as f:
        cfg = yaml.safe_load(f)['ui_view_config']
    hub = cfg['hub']
    assert hub['object_types'] == ['territory']
    assert hub['default_tab'] == 'territory'
    scope = hub['scope']
    assert scope['type'] == 'hierarchy'
    assert scope['object'] == 'territory'
    assert scope['scope_key'] == 'territory'
    assert scope['parent_field'] == 'parent_id'
    # 勾选节点 → 右表按 id__in 过滤（effective = 勾选 ∪ 子孙）
    assert hub['filters']['territory']['field'] == 'id'


from meta.migrations.v135__territory_hub import (  # noqa: E402
    MENU_CODE,
    PAGE_TYPE_NEW,
    PAGE_TYPE_OLD,
    migrate_conn,
    rollback_conn,
    verify_conn,
)


def _stub_conn(tmp_path: Path, page_type: str = PAGE_TYPE_OLD,
               with_menus: bool = True, with_row: bool = True):
    """最小 menus 表 + 一行 territory-list 菜单（兼容连接，双后端通用）。"""
    from meta.tests.test_db_support import new_compat_conn

    conn = new_compat_conn('territory_hub.db', tmp_path=tmp_path)
    if with_menus:
        conn.execute(
            'CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'menu_code TEXT, menu_name TEXT, page_type TEXT)')
        conn.commit()
    if with_row:
        seed_row(conn, 'menus', menu_code=MENU_CODE, menu_name='销售区域',
                 page_type=page_type)
    return conn


class TestMigrationV135:
    def test_switches_page_type(self, tmp_path):
        conn = _stub_conn(tmp_path)
        try:
            assert migrate_conn(conn) is True
            conn.commit()
            assert verify_conn(conn) is True
            row = conn.execute(
                'SELECT page_type FROM menus WHERE menu_code = ?',
                (MENU_CODE,)).fetchone()
            assert row[0] == PAGE_TYPE_NEW
        finally:
            conn.close()

    def test_rerun_is_idempotent(self, tmp_path):
        conn = _stub_conn(tmp_path)
        try:
            assert migrate_conn(conn) is True
            conn.commit()
            assert migrate_conn(conn) is True
            conn.commit()
            row = conn.execute(
                'SELECT COUNT(*) FROM menus WHERE menu_code = ?',
                (MENU_CODE,)).fetchone()
            assert row[0] == 1
            assert verify_conn(conn) is True
        finally:
            conn.close()

    def test_missing_menus_table_fails(self, tmp_path):
        conn = _stub_conn(tmp_path, with_menus=False, with_row=False)
        try:
            assert migrate_conn(conn) is False
            assert verify_conn(conn) is False
        finally:
            conn.close()

    def test_menu_row_missing_skips(self, tmp_path):
        """menus 表在但菜单行缺失（v132 未执行）→ 迁移跳过，verify 不通过"""
        conn = _stub_conn(tmp_path, with_row=False)
        try:
            assert migrate_conn(conn) is True
            conn.commit()
            assert verify_conn(conn) is False
        finally:
            conn.close()

    def test_rollback_restores_object_list(self, tmp_path):
        conn = _stub_conn(tmp_path)
        try:
            assert migrate_conn(conn) is True
            conn.commit()
            assert rollback_conn(conn) is True
            conn.commit()
            row = conn.execute(
                'SELECT page_type FROM menus WHERE menu_code = ?',
                (MENU_CODE,)).fetchone()
            assert row[0] == PAGE_TYPE_OLD
            assert verify_conn(conn) is False
        finally:
            conn.close()