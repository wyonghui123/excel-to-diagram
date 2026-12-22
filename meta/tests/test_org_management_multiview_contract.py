# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""[OM-UI-P0 2026-12-19] 组织管理多视图元数据/单一事实契约测试。"""
import unittest
from pathlib import Path

from meta.core import yaml_compat as yaml
from meta.core.yaml_loader import (
    parse_ui_detail_tab,
    parse_ui_list_view_config,
    parse_ui_view_config,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / 'meta' / 'schemas'
FACADE = ROOT / 'meta' / 'api' / 'org_structure_api.py'

ALLOWED_CONTEXT_KEYS = {'as_of', 'include_history'}
FORBIDDEN_TREE_KEYS = {'legacy_fallback', 'source', 'scope_entity', 'view_field', 'badge_map'}
TREE_KINDS = {'org_hierarchy', 'position_hierarchy', 'bo_tree'}


def _load(name):
    with open(SCHEMAS / ('%s.yaml' % name), 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


class OrgManagementMultiviewMetadataTest(unittest.TestCase):
    def setUp(self):
        self.org = _load('org')
        self.hub = (self.org.get('ui_view_config') or {}).get('hub') or {}

    def test_hub_tabs_and_perspectives(self):
        self.assertEqual(self.hub.get('object_types'), [
            'org', 'org_unit', 'position', 'employee',
            'org_role_assignment', 'org_adjustment',
        ])
        self.assertEqual(self.hub.get('default_tab'), 'org')
        tabs = self.hub.get('tabs') or {}
        for tab in self.hub['object_types']:
            self.assertTrue(tabs.get(tab), '缺少 tab %s 标签' % tab)

        vc = self.hub.get('view_context') or {}
        self.assertTrue(vc.get('enabled'))
        self.assertEqual(vc.get('default_as_of'), 'today')
        self.assertTrue(vc.get('allow_history'))
        keys = [p.get('key') for p in vc.get('perspectives') or ()]
        self.assertEqual(keys, ['org', 'position', 'people', 'permission'])
        for perspective in vc['perspectives']:
            self.assertTrue(perspective.get('label'))
            self.assertTrue(perspective.get('tree_views'))
            self.assertIn(perspective.get('default_tree_view'), perspective['tree_views'])
            for tab in perspective.get('tabs') or ():
                self.assertIn(tab, self.hub['object_types'])

    def test_tree_views_contract(self):
        tree_views = self.hub.get('tree_views') or {}
        self.assertTrue(tree_views)
        for key, view in tree_views.items():
            self.assertTrue(view.get('label'), 'tree_views.%s 缺 label' % key)
            self.assertIn(view.get('kind'), TREE_KINDS)
            self.assertTrue(view.get('tree_endpoint'))
            self.assertTrue(view.get('scope_key'))
            self.assertFalse(FORBIDDEN_TREE_KEYS & set(view))
        # perspectives 引用的视图均已声明
        declared = set(tree_views)
        for perspective in (self.hub.get('view_context') or {}).get('perspectives') or ():
            for view_key in perspective.get('tree_views') or ():
                self.assertIn(view_key, declared)

    def test_scope_resolve_and_filters(self):
        resolve = self.hub.get('scope_resolve') or {}
        self.assertEqual(resolve.get('endpoint'), '/api/v1/org-structure/hierarchy/scope-resolve')
        self.assertEqual(str(resolve.get('method')).lower(), 'post')
        filters = self.hub.get('filters') or {}
        for tab in self.hub['object_types']:
            rule = filters.get(tab) or {}
            self.assertTrue(rule.get('scope_resolve'), '%s 未走 scope_resolve' % tab)
            self.assertTrue(rule.get('target_field') or rule.get('scope_field'))
            self.assertNotIn('view_field', rule)
            self.assertNotIn('bridge', rule)

    def test_list_data_sources_for_all_tabs(self):
        expected = {
            'org': '/api/v1/org-structure/orgs',
            'org_unit': '/api/v1/org-structure/org-units',
            'position': '/api/v1/org-structure/positions',
            'employee': '/api/v1/org-structure/employees',
            'org_role_assignment': '/api/v1/org-structure/roles',
            'org_adjustment': '/api/v1/org-structure/adjustments',
        }
        for name, url in expected.items():
            schema = self.org if name == 'org' else _load(name)
            ds = ((schema.get('ui_view_config') or {}).get('list') or {}).get('data_source') or {}
            self.assertEqual(ds.get('url'), url, '%s data_source.url 不符' % name)
            self.assertEqual(ds.get('method'), 'get')
            self.assertTrue(ds.get('items_path'))
            self.assertTrue(ds.get('total_path'))
            self.assertTrue(ds.get('params_map'))
            mapping = ds.get('params_from_context') or {}
            self.assertEqual(mapping.get('as_of'), 'as_of')
            self.assertEqual(mapping.get('include_history'), 'include_history')
            for value in mapping.values():
                self.assertIn(value, ALLOWED_CONTEXT_KEYS)

    def test_detail_remote_table_sections(self):
        detail = (self.org.get('ui_view_config') or {}).get('detail') or {}
        tabs = {tab.get('id'): tab for tab in detail.get('tabs') or ()}
        for tab_id, endpoint in (
            ('org_summary', '/api/v1/org-structure/orgs/{id}/summary'),
            ('org_roles', '/api/v1/org-structure/roles'),
            ('org_positions', '/api/v1/org-structure/positions'),
            ('org_versions', '/api/v1/org-structure/entity-versions'),
        ):
            tab = tabs.get(tab_id)
            self.assertIsNotNone(tab, '缺少分区 %s' % tab_id)
            self.assertEqual(tab.get('type'), 'remote_table')
            self.assertEqual(tab.get('endpoint'), endpoint)
            self.assertTrue(tab.get('columns'))
            mapping = tab.get('params_from_context') or {}
            self.assertTrue(mapping)
            for value in mapping.values():
                self.assertIn(value, ALLOWED_CONTEXT_KEYS)
        preview = tabs.get('permission_preview') or {}
        self.assertEqual(preview.get('type'), 'readonly_aggregate')
        self.assertEqual((preview.get('params_from_context') or {}).get('as_of'), 'as_of')

    def test_detail_p2_sections_and_actions(self):
        detail = (self.org.get('ui_view_config') or {}).get('detail') or {}
        tabs = {tab.get('id'): tab for tab in detail.get('tabs') or ()}
        # P2：组织摘要列含当前视图上级/安全上级/主负责人扁平名
        summary_cols = {c.get('field') for c in tabs['org_summary'].get('columns') or ()}
        self.assertTrue({
            'primary_manager_name', 'security_parent_name',
            'management_parent_name', 'open_position_count',
        } <= summary_cols)
        # P2：角色分区动作声明完整（section assign + row end/activate/deactivate）
        role_actions = {a.get('key'): a for a in tabs['org_roles'].get('actions') or ()}
        self.assertEqual(set(role_actions), {'assign', 'end', 'activate', 'deactivate'})
        self.assertEqual(role_actions['assign'].get('scope'), 'section')
        self.assertEqual(role_actions['assign'].get('action'), 'org_role_assignment.assign')
        self.assertTrue(role_actions['assign'].get('input_fields'))
        self.assertEqual(role_actions['end'].get('action'), 'org_role_assignment.end')
        self.assertEqual(role_actions['end']['input_fields'][0]['field'], 'effective_to')
        for key in ('end', 'activate', 'deactivate'):
            self.assertEqual(role_actions[key].get('scope', 'row'), 'row')
            self.assertTrue(role_actions[key].get('confirm_message'))
        # P2：岗位/人员/历史各自独立只读分区
        self.assertIn('org_employees', tabs)
        self.assertEqual(tabs['org_employees'].get('query', {}).get('security_org_id'), '{id}')
        self.assertIn('org_hierarchy_versions', tabs)
        self.assertEqual(tabs['org_hierarchy_versions'].get('query', {}).get('purpose'), 'security')
        self.assertIn('org_adjustments', tabs)
        self.assertEqual(tabs['org_adjustments'].get('query', {}).get('org_ids'), '{id}')
        position_cols = {c.get('field') for c in tabs['org_positions'].get('columns') or ()}
        self.assertTrue({'headcount', 'vacancy_count', 'fte_capacity', 'headcount_limit'} <= position_cols)

    def test_p3_management_and_wizard_declarations(self):
        vc = self.hub.get('view_context') or {}
        management = vc.get('management') or {}
        self.assertEqual(management.get('label'), '层级管理')
        self.assertEqual(management.get('permission'), 'org_hierarchy:read')
        self.assertEqual(management.get('object_types'),
                         ['org_hierarchy_def', 'org_hierarchy_version'])
        self.assertIn(management.get('default_tab'), management.get('object_types') or ())
        wizard = vc.get('wizard') or {}
        self.assertEqual(wizard.get('label'), '发起调整')
        self.assertEqual(wizard.get('action'), 'org_adjustment.create')
        self.assertEqual(wizard.get('permission'), 'org_adjustment:create')
        self.assertEqual(wizard.get('target_tab'), 'org_adjustment')
        field_names = [f.get('field') for f in wizard.get('fields') or ()]
        self.assertEqual(field_names, ['title', 'effective_date', 'scope_entities', 'reason'])
        item_fields = [f.get('field') for f in (wizard.get('items') or {}).get('item_fields') or ()]
        self.assertEqual(item_fields, ['item_type', 'target_entity', 'target_id', 'payload'])
        # 写入口声明在 org_adjustment action_runtime 中（service action，不新增写 facade）
        adj = _load('org_adjustment')
        runtime = {r.get('action_ref'): r for r in adj.get('action_runtime') or ()}
        create_action = runtime.get('org_adjustment.create') or {}
        self.assertEqual(create_action.get('method'), 'create_draft_with_items')
        self.assertEqual(create_action.get('permission'), 'org_adjustment:create')
        self.assertTrue(create_action.get('arg_map'))
        runtime_cfg = vc.get('runtime_config') or {}
        self.assertEqual(runtime_cfg.get('endpoint'), '/api/v1/org-structure/runtime-config')
        bindings = runtime_cfg.get('readonly_bindings') or []
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0].get('object'), 'org')
        self.assertEqual(bindings[0].get('field'), 'parent_id')
        self.assertEqual(bindings[0].get('flag'), 'adjustment_enforced')
        self.assertTrue(bindings[0].get('hint'))

    def test_remote_table_fields_flow_into_ui_config_props(self):
        raw = _load('org')
        ui_cfg = (raw.get('ui_view_config') or {})
        # loader 层：remote_table 字段收进既有 props（旧对象输出零新增 key）
        tab = parse_ui_detail_tab({
            'id': 'roles', 'label': '角色', 'type': 'remote_table',
            'endpoint': '/api/v1/org-structure/roles',
            'query': {'org_id': '{id}'},
            'params_from_context': {'as_of': 'as_of'},
            'row_key': 'id',
            'columns': [{'field': 'role_code', 'label': '角色'}],
            'empty_text': '暂无',
        })
        self.assertEqual(tab.endpoint, '/api/v1/org-structure/roles')
        self.assertEqual(tab.props.get('params_from_context'), {'as_of': 'as_of'})
        self.assertEqual(tab.props.get('row_key'), 'id')
        self.assertEqual(tab.props.get('empty_text'), '暂无')
        # hub 新键在 ui_view_config 解析后原样保留
        parsed = parse_ui_view_config(ui_cfg, raw.get('fields') or [])
        for key in ('view_context', 'tree_views', 'scope_resolve'):
            self.assertIn(key, parsed.hub or {})
        # [E2E 回归] 列表 data_source 的 params_from_context 必须透传到运行期 ui-meta
        self.assertEqual(
            parsed.list.data_source.get('params_from_context'),
            {'as_of': 'as_of', 'include_history': 'include_history'})

    def test_list_data_source_params_from_context_whitelist(self):
        cfg = parse_ui_list_view_config({
            'data_source': {
                'url': '/api/v1/demo/items',
                'items_path': 'data.items',
                'params_map': {'as_of': 'as_of'},
                'params_from_context': {'as_of': 'as_of', 'include_history': 'include_history'},
            }
        })
        self.assertEqual(cfg.data_source['params_from_context'], {
            'as_of': 'as_of', 'include_history': 'include_history'})
        with self.assertRaises(ValueError):
            parse_ui_list_view_config({
                'data_source': {
                    'url': '/api/v1/demo/items',
                    'params_from_context': {'view': 'perspective'},
                }
            })

    def test_data_source_only_view_config_keeps_declaration_and_auto_columns(self):
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.services.view_config_service import view_config_service
        register_from_directory(get_yaml_schema_dir())
        view_config_service.invalidate_cache('position')
        view_config_service.invalidate_cache('org_unit')
        for object_type, suffix in (
            ('position', '/org-structure/positions'),
            ('org_unit', '/org-structure/org-units'),
        ):
            cfg = view_config_service.get_or_build_view_config(object_type)
            self.assertTrue(cfg.list.data_source['url'].endswith(suffix),
                            '%s data_source 被自动生成覆盖' % object_type)
            self.assertTrue(cfg.list.columns, '%s 自动列未补齐' % object_type)
            self.assertEqual(
                cfg.list.data_source.get('params_from_context', {}).get('as_of'),
                'as_of')

    def test_ui_actions_input_fields(self):
        role = _load('org_role_assignment')
        end_action = (role.get('ui_actions') or {}).get('end') or {}
        self.assertEqual(end_action.get('action'), 'org_role_assignment.end')
        self.assertEqual(end_action.get('permission'), 'org_role:end')
        self.assertEqual(end_action['input_fields'][0]['field'], 'effective_to')
        self.assertEqual(end_action['input_fields'][0]['type'], 'date')
        self.assertTrue(end_action['input_fields'][0]['required'])

        adj = _load('org_adjustment')
        cancel = (adj.get('ui_actions') or {}).get('cancel') or {}
        self.assertEqual(cancel.get('action'), 'org_adjustment.cancel')
        self.assertTrue(cancel.get('confirm_message'))
        self.assertEqual(cancel['input_fields'][0]['field'], 'reason')
        self.assertEqual(cancel['input_fields'][0]['type'], 'textarea')
        self.assertTrue((adj.get('ui_actions') or {}).get('publish', {}).get('confirm_message'))

        version = _load('org_hierarchy_version')
        publish = (version.get('ui_actions') or {}).get('publish') or {}
        self.assertEqual(publish.get('action'), 'org_hierarchy_version.publish')
        self.assertTrue(publish.get('confirm_message'))
        fields = {f.get('field'): f for f in publish.get('input_fields') or ()}
        self.assertEqual(fields['effective_from'].get('type'), 'date')
        self.assertTrue(fields['effective_from'].get('required'))
        self.assertEqual(fields['change_note'].get('type'), 'text')
        self.assertFalse(fields['change_note'].get('required'))


class OrgStructureFacadeSsotTest(unittest.TestCase):
    def setUp(self):
        self.source = FACADE.read_text(encoding='utf-8')

    def test_no_recursive_sql_or_auth_table_access(self):
        self.assertNotIn('WITH RECURSIVE', self.source.upper())
        # 禁止直接 SQL 访问授权表（服务方法 get_org_members 是允许的薄委托）
        for forbidden in ('FROM org_members', 'FROM org_permission_sets',
                          "'org_members'", "'org_permission_sets'", 'permission_sets'):
            self.assertNotIn(forbidden, self.source)
        # 历史负责人不得读取投影列
        self.assertNotIn('orgs.manager_id', self.source)
        self.assertNotIn('manager_id', self.source.replace('manager_employee_id', ''))

    def test_delegates_existing_services(self):
        for service in (
            'OrgHierarchyService', 'OrgRoleService', 'PositionHierarchyService',
            'OrgAdjustmentService', 'OrgScopeService',
        ):
            self.assertIn(service, self.source)

    def test_v1_sunset_whitelist_covers_org_structure(self):
        # [E2E 回归] 生产入口 v1 CRUD 日落中间件必须放行独立只读 facade
        server_src = (ROOT / 'meta' / 'server.py').read_text(encoding='utf-8')
        self.assertIn("'org-structure'", server_src)

    def test_as_of_and_empty_sentinel_contract(self):
        self.assertIn('as_of_not_supported', self.source)
        self.assertIn('selected_node_ids', self.source)
        self.assertIn('include_descendants', self.source)
        self.assertIn('targets', self.source)
        # scope-resolve 授权码覆盖只读权限
        for perm in ('org_hierarchy:read', 'org_role:read', 'position_hierarchy:read',
                     'org_adjustment:read'):
            self.assertIn(perm, self.source)


class OrgClassificationCascadeContractTest(unittest.TestCase):
    def test_org_subtype_depends_on_uses_domain_policy_resolver(self):
        data = _load('org')
        fields = {f['id']: f for f in data['fields']}
        vh = fields['org_subtype']['value_help']
        dep = vh['source']['depends_on']
        self.assertEqual(dep['parent_field'], 'org_kind')
        self.assertEqual(dep['resolver'], 'meta.core.org_domain:get_subtypes_for_kind')
        self.assertTrue(dep.get('required', True))
        bindings = vh['behavior']['parameter_bindings']
        self.assertTrue(any(b['local_field'] == 'org_kind' and b.get('required') for b in bindings))
        # 不复制第二份值域：resolver 返回合法子类型集合
        from meta.core.org_domain import get_subtypes_for_kind
        self.assertEqual(list(get_subtypes_for_kind('legal_entity')), ['company'])
        self.assertIn('business_unit', get_subtypes_for_kind('operating_unit'))

    def test_enum_provider_dependency_filters_and_requires_parent(self):
        from meta.core.models_value_help import ValueHelpSource
        from meta.core.value_help_providers import EnumValueHelpProvider

        captured = {}

        class _StubBoProvider:
            def search(self, query, search_fields, filters, page, page_size, sort, user_context=None):
                captured['filters'] = dict(filters)
                return {'data': [{'value': 'company', 'display': '公司', 'code': 'company'}],
                        'total': 1, 'has_more': False}

        source = ValueHelpSource(
            type='enum', enum_type_id='org_subtype',
            depends_on={
                'parent_field': 'org_kind',
                'resolver': 'meta.core.org_domain:get_subtypes_for_kind',
                'required': True,
            },
        )
        provider = EnumValueHelpProvider(source)
        provider._bo_provider = _StubBoProvider()
        result = provider.search('', [], {'org_kind': 'legal_entity'}, 1, 20, [], None)
        self.assertEqual(result['total'], 1)
        self.assertEqual(captured['filters'].get('code__in'), 'company')
        self.assertNotIn('org_kind', captured['filters'])
        # 缺父级字段值 → 空集（级联未选）
        self.assertEqual(provider.search('', [], {}, 1, 20, [], None)['total'], 0)

    def test_org_type_not_primary_filter_and_trace_spec_declared(self):
        data = _load('org')
        # 过滤主维度只有 org_kind/org_subtype，不含兼容列 org_type
        filter_spec = data['ui_view_config']['list'].get('filters') or []
        filter_fields = [f.get('field') for f in filter_spec]
        self.assertIn('org_kind', filter_fields)
        self.assertIn('org_subtype', filter_fields)
        self.assertNotIn('org_type', filter_fields)
        detail = data['ui_view_config']['detail']
        preview = [t for t in detail['tabs'] if t.get('id') == 'permission_preview'][0]
        self.assertEqual(preview['trace_spec']['path_key'], 'security_path')
        self.assertEqual(preview['trace_spec']['trace_key'], 'source_trace')
        self.assertEqual(preview['trace_spec']['notes_key'], 'non_permission_notes')
        binding = data['ui_view_config']['hub']['view_context']['runtime_config']['readonly_bindings'][0]
        self.assertTrue(binding.get('inactive_hint'))


if __name__ == '__main__':
    unittest.main()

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
