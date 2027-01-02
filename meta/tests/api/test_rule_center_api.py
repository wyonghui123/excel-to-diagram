# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批224 双后端化：SQLite 分支保留原直连夹具，PG 分支走 compat 连接
"""规则中心 P1 只读层测试（spec v1.6 FR-014 / FR-015，IF-006 / IF-007）。

覆盖：
  1. 视图元数据（rule_center_view.yaml）可加载、8 页签、来源/动作封闭枚举校验；
  2. 目录聚合返回统一契约（items/total/sources/not_instrumented）；
  3. 可配置规则只来自控制参数与行类型（spec §9.6.1）；
  4. 未知 rule_key 详情返回 None（API 层映射 404 RULE_NOT_FOUND）；
  5. 非法视图元数据被拒绝（防前端壳渲染出脏结构）；
  6. rule-trace 路由与 bo_v2 的 `/<object_type>/<path:obj_id>` 不冲突。
"""

import pytest
from flask import Flask

from meta.api.bo_api import bo_bp
from meta.api.rule_center_api import rule_trace_bp
from meta.services.rule_catalog_service import (
    NOT_INSTRUMENTED,
    SOURCES,
    RuleCatalogError,
    RuleCatalogService,
    _ADAPTERS,
)


@pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _tds.release_session_env()


@pytest.fixture(scope='module')
def service():
    return RuleCatalogService()


# ---------------------------------------------------------------------------
# 视图元数据
# ---------------------------------------------------------------------------

def test_view_config_has_expected_tabs(service):
    config = service.get_view_config()

    assert config.get('version') == 2
    assert config.get('title')

    tabs = config['tabs']
    tab_ids = [tab['id'] for tab in tabs]
    # [§4.7 2026-11-21] 集合包含断言：新增页签不再需要改这里
    assert {
        'all', 'control_parameter', 'line_type', 'doc_flow', 'approval',
        'validation', 'state_machine', 'numbering', 'reverse_contract',
        'notification', 'simulate', 'health', 'trace', 'holds',
    } <= set(tab_ids)
    assert len(set(tab_ids)) == len(tab_ids)

    for tab in tabs:
        for source in tab.get('sources') or []:
            assert source in SOURCES


def test_view_config_labels_cover_columns(service):
    config = service.get_view_config()
    column_labels = config.get('column_labels') or {}
    filter_labels = config.get('filter_labels') or {}

    assert column_labels, '规则中心必须声明列显示名映射'
    assert filter_labels, '规则中心必须声明筛选显示名映射'

    for tab in config['tabs']:
        for column in tab.get('columns') or []:
            assert column in column_labels, f'列 {column} 缺少中文显示名'


def test_view_config_rejects_unknown_source(tmp_path):
    bad = tmp_path / 'bad_view.yaml'
    bad.write_text(
        'version: 1\ntabs:\n  - id: x\n    sources: [no_such_source]\n',
        encoding='utf-8',
    )

    with pytest.raises(RuleCatalogError):
        RuleCatalogService(view_path=str(bad)).get_view_config()


# ---------------------------------------------------------------------------
# 目录聚合
# ---------------------------------------------------------------------------

def test_list_rules_contract(service):
    result = service.list_rules(limit=5)

    assert set(result) >= {
        'items', 'total', 'limit', 'offset', 'sources', 'not_instrumented',
    }
    assert result['limit'] == 5
    assert result['total'] >= len(result['items'])
    assert result['not_instrumented'] == list(NOT_INSTRUMENTED)

    for source in NOT_INSTRUMENTED:
        # 已实现只读 adapter 的来源（sourcing 灰度期）如实返回 ok；
        # 完全没有读取入口的来源仍标记 not_instrumented。
        expected = 'ok' if source in _ADAPTERS else 'not_instrumented'
        assert result['sources'].get(source) == expected

    for item in result['items']:
        assert item['rule_key']
        assert item['source'] in SOURCES
        assert item['layer'] in ('L1', 'L2')
        assert isinstance(item['configurable'], bool)


def test_configurable_rules_only_db_sources(service):
    result = service.list_rules(configurable=True, limit=500)

    sources = {item['source'] for item in result['items']}
    assert sources <= {'control_parameter', 'line_type'}


def test_filters_are_composable(service):
    result = service.list_rules(sources=['doc_flow'], status='active', limit=500)

    for item in result['items']:
        assert item['source'] == 'doc_flow'
        assert item['status'] == 'active'


def _dimension_item(rule_key, **overrides):
    item = {
        'rule_key': rule_key,
        'name': rule_key,
        'source': 'bo_yaml',
        'source_tags': [],
        'rule_type': 'trigger',
        'scope_bo': '',
        'factors': {},
        'detail': {},
        'configurable': False,
        'status': 'active',
        'layer': 'L1',
        'severity': '',
        'enabled': True,
    }
    item.update(overrides)
    return item


def test_list_rules_dimension_filters(service, monkeypatch):
    """维度筛选下沉：scope_bo 顶层，其余兼容 factors/detail 的 `<key>` 与 `<key>_id`。"""
    items = [
        _dimension_item(
            'doc_flow:sales_to_shipment',
            scope_bo='sales_order',
            factors={'source_bo': 'sales_order', 'target_bo': 'shipment'},
        ),
        _dimension_item(
            'control_parameter:ABC',
            detail={'document_type': 301},
            factors={'document_type_id': 301, 'line_type_id': 12,
                     'item_group_id': 7},
        ),
        _dimension_item(
            'approval:purchase_order',
            scope_bo='purchase_order',
        ),
    ]
    monkeypatch.setattr(
        service, '_collect',
        lambda include_draft=False: (items, {'bo_yaml': 'ok'}),
        raising=False)

    assert service.list_rules(source_bo='sales_order')['total'] == 1
    assert service.list_rules(target_bo='shipment')['total'] == 1
    assert service.list_rules(document_type='301')['total'] == 1
    assert service.list_rules(line_type='12')['total'] == 1
    assert service.list_rules(item_group='7')['total'] == 1
    assert service.list_rules(scope_bo='purchase_order')['total'] == 1
    assert service.list_rules(scope_bo='no_such_bo')['total'] == 0


def test_get_rule_available_actions(service, monkeypatch):
    """动作可用性由后端判定：最新 SAVE 带 draft_id ⇒ publish；无 PUBLISH ⇒ rollback False。"""
    import meta.core.rule_targets as targets
    import meta.services.rule_config_publish_service as publish_mod

    items = [_dimension_item('control_parameter:ABC', configurable=True)]
    monkeypatch.setattr(
        service, '_collect',
        lambda include_draft=True: (items, {'bo_yaml': 'ok'}),
        raising=False)
    monkeypatch.setattr(
        targets, 'target_for_rule_key', lambda key: 'control_parameter_value')

    class FakePublishService:
        def history(self, target=None, rule_key=None, limit=20):
            return {'items': [{'action': 'SAVE',
                               'extra': {'draft_id': 9}}], 'total': 1}

    monkeypatch.setattr(
        publish_mod, 'get_rule_config_publish_service',
        lambda: FakePublishService())

    rule = service.get_rule('control_parameter:ABC')
    actions = rule['available_actions']
    assert actions['edit_config'] is True
    assert actions['publish'] is True
    assert actions['rollback'] is False
    assert actions['reasons']['rollback'] == 'no_published_version'

    # 非可配置来源：全部 false 且给出 not_configurable
    non_target = _dimension_item('bo_yaml:x')
    monkeypatch.setattr(
        service, '_collect',
        lambda include_draft=True: ([non_target], {'bo_yaml': 'ok'}),
        raising=False)
    monkeypatch.setattr(targets, 'target_for_rule_key', lambda key: None)
    actions = service.get_rule('bo_yaml:x')['available_actions']
    assert actions == {
        'edit_config': False,
        'publish': False,
        'rollback': False,
        'reasons': {
            'edit_config': 'not_configurable',
            'publish': 'not_configurable',
            'rollback': 'not_configurable',
        },
    }


def test_view_config_notification_options_and_p2(service):
    """通知枚举与 P2 标记由后端 view-config 下发（前端不再硬编码）。"""
    config = service.get_view_config()
    options = config['notification_options']

    assert 'bo.status_changed' in options['events']
    assert options['channels'] == ['in_app', 'webhook', 'im', 'email', 'sms']
    assert {entry['id'] for entry in options['recipient_kinds']} == {
        'record_owner', 'creator', 'role', 'user', 'followers'}
    assert {entry['id'] for entry in options['dedupe_modes']} == {
        'per_event', 'per_recipient'}

    tabs = {tab['id']: tab for tab in config['tabs']}
    assert tabs['all']['p2'] is True
    assert tabs['notification']['p2'] is True
    assert tabs['health']['p2'] is False
    assert tabs['holds']['p2'] is False


def test_notification_descriptor_exposes_routing_fields(monkeypatch):
    """通知规则路由字段由 descriptor 透出（页签列直接消费，不在前端解析规则）。"""
    from types import SimpleNamespace

    import meta.core.models as models_mod
    import meta.core.rule_provider as provider_mod
    import meta.services.rule_catalog_service as catalog

    rule = SimpleNamespace(
        id='R-N1', name='通知规则', rule_type='trigger',
        source_tags=['notification'], condition='status == "approved"',
        action='', message='', error_code='', target_fields=[], triggers=[],
        recipients=[{'kind': 'record_owner'},
                    {'kind': 'role', 'value': 'pm'}],
        channels=['in_app', 'webhook'], event_name='bo.status_changed',
        dedupe='per_recipient', enabled=True, priority=10, version='',
        effective_from='', effective_to='', severity='', custom={},
        hit_policy='', order_by=[],
    )
    monkeypatch.setattr(models_mod.registry, 'get_all',
                        lambda: {'sales_order': object()})
    monkeypatch.setattr(provider_mod, 'get_rule_provider',
                        lambda: SimpleNamespace(get_rules=lambda obj: [rule]))

    rows = catalog._bo_yaml_descriptors()
    item = next(row for row in rows if 'notification' in row['source_tags'])
    detail = item['detail']

    assert detail['event_name'] == 'bo.status_changed'
    assert detail['channels'] == ['in_app', 'webhook']
    assert detail['recipient_kinds'] == ['record_owner', 'role']
    assert detail['dedupe'] == 'per_recipient'
    assert detail['condition_summary'] == 'status == "approved"'


def test_doc_flow_descriptors_come_from_rule_table(tmp_path, monkeypatch):
    """单据流页签必须真正读到 doc_flow_rule（此前 ImportError 被 _collect 吞掉 → 恒 0 行）。"""
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    import meta.services.rule_catalog_service as catalog_mod
    from meta.core.datasource import get_data_source
    from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules

    from meta.tests import test_db_support as _tds
    if _tds.current_backend() == 'sqlite':
        ds = get_data_source('sqlite', database=str(tmp_path / 'platform.db'))
    else:
        ds = _tds.new_compat_conn('platform.db', tmp_path=tmp_path)
    ensure_doc_flow_rule_table(ds)
    upsert_rules(ds, [{
        'rule_id': 'sales_order_to_shipment',
        'source_bo': 'sales_order',
        'target_bo': 'shipment',
        'source_qty_field': 'quantity',
        'pool': 'unshipped_qty',
        'field_map': {'quantity': 'quantity'},
        'split_key': ['order_no'],
        'target_line_bo': 'shipment_line',
        'head_fk_field': 'shipment_id',
        'display_fields': ['order_no', 'item_name'],
    }])
    monkeypatch.setattr(catalog_mod, '_meta_db', lambda: ds)

    result = catalog_mod.RuleCatalogService().list_rules(
        sources=['doc_flow'], limit=50)

    assert result['sources']['doc_flow'] == 'ok'
    assert result['total'] == 1

    item = result['items'][0]
    assert item['rule_key'] == 'doc_flow:sales_order_to_shipment'
    assert item['factors']['pool'] == 'unshipped_qty'

    detail = item['detail']
    assert detail['field_map'] == {'quantity': 'quantity'}
    assert detail['split_key'] == ['order_no']
    assert detail['pool'] == 'unshipped_qty'
    assert detail['source_qty_field'] == 'quantity'
    assert detail['target_line_bo'] == 'shipment_line'
    assert detail['head_fk_field'] == 'shipment_id'
    assert detail['display_fields'] == ['order_no', 'item_name']

    # FR-013：节点组为只读增量字段，既有 detail 键保持不变。
    node_group = detail['node_group']
    assert node_group['group_id'] == 'sales_order'
    assert node_group['node_role'] == 'header'
    assert [node['bo'] for node in node_group['nodes']] == [
        'sales_order', 'sales_order_line', 'sales_order_schedule']
    assert node_group['degraded'] is False

    # TBD-007 P0：计划行角色与头字段契约均为只读增量字段。
    assert detail['source_role'] == 'header'
    contract = detail['header_contract']
    assert contract['mode'] == 'rule_headed'
    assert contract['head_bo'] == 'shipment'
    assert contract['split_key'] == ['order_no']
    assert contract['required_missing'] == [
        'delivery_no', 'order_id', 'ship_from_location_id',
        'ship_to_address_text']
    assert contract['degraded'] is True
    assert contract['reasons'] == ['header_field_uncovered']


def test_unknown_rule_key_returns_none(service):
    assert service.get_rule('no_such_rule_key') is None


# ---------------------------------------------------------------------------
# 路由优先级
# ---------------------------------------------------------------------------

def test_rule_trace_route_wins_over_generic_bo_route():
    app = Flask(__name__)
    app.register_blueprint(bo_bp)
    app.register_blueprint(rule_trace_bp)

    adapter = app.url_map.bind('')
    endpoint, _ = adapter.match('/api/v2/bo/sales_order/1/rule-trace', method='GET')

    assert endpoint.endswith('get_rule_trace')


# ---------------------------------------------------------------------------
# 单据规则推导（FR-015 / IF-007）
# ---------------------------------------------------------------------------

class TestRuleTraceService:
    @classmethod
    def setup_class(cls):
        from meta.core.rule_trace_service import RuleTraceService

        cls.service = RuleTraceService()

    def test_envelope_contract(self):
        result = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            scenarios='default,doc_flow',
        )

        assert result['object_type'] == 'sales_order'
        assert result['factors']['org_id'] == 1
        assert len(result['scenarios']) == 2

        for envelope in result['scenarios']:
            assert set(envelope) >= {
                'ok', 'scenario', 'decision', 'kind', 'rule_id', 'source',
                'reason', 'factors', 'elapsed_ms',
            }
            assert envelope['kind'] in ('hit', 'miss', 'skip', 'error', 'info')

    def test_factor_sources_precedence(self):
        # 单据自带 org_id -> record；请求显式传 org_id -> override；其余无值 -> missing
        result = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            scenarios=['default'],
        )
        assert result['factor_sources']['org_id'] == 'record'
        assert result['factor_sources']['document_type_id'] == 'missing'

        overridden = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            dims={'org_id': 9},
            scenarios=['default'],
        )
        assert overridden['factors']['org_id'] == 9
        assert overridden['factor_sources']['org_id'] == 'override'

    def test_default_detail_lists_all_rules(self):
        result = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            scenarios=['default'],
        )
        envelope = result['scenarios'][0]
        assert isinstance(envelope.get('detail', {}).get('rules'), list)
        for entry in envelope['detail']['rules']:
            assert entry['status'] in ('applied', 'skipped', 'not_matched')

    def test_control_parameter_all_codes_missing(self):
        result = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            scenarios=['control_parameter'],
            codes=['__no_such_parameter__'],
        )
        envelope = result['scenarios'][0]
        assert envelope['decision'] == 'missing'
        assert envelope['kind'] == 'miss'
        assert envelope['reason'] == 'all_codes_missing'
        assert envelope['detail']['missing'] == ['__no_such_parameter__']

    def test_default_scenarios_exclude_permission(self):
        from meta.core.rule_trace_service import TRACE_SCENARIOS

        assert 'permission' not in TRACE_SCENARIOS

    def test_control_parameter_requires_codes(self):
        result = self.service.build(
            'sales_order',
            data={'status': 'draft', 'org_id': 1},
            scenarios=['control_parameter'],
        )

        envelope = result['scenarios'][0]
        assert envelope['decision'] == 'skipped'
        assert envelope['reason'] == 'no_codes_requested'

    def test_invalid_scenario_rejected(self):
        from meta.core.rule_trace_service import RuleTraceError

        with pytest.raises(RuleTraceError):
            self.service.build(
                'sales_order', data={'status': 'draft'}, scenarios=['nope'])

    def test_unknown_object_type_rejected(self):
        from meta.core.rule_trace_service import RuleTraceNotFound

        with pytest.raises(RuleTraceNotFound):
            self.service.build('no_such_bo', data={'status': 'draft'})

    # ------------------------------------------------------------------
    # L1 运行期节点字段（spec §11.3）
    # ------------------------------------------------------------------

    def test_node_fields_and_seq(self):
        from meta.core.rule_trace_service import STAGE_MAP

        result = self.service.build(
            'sales_order', data={'status': 'draft', 'org_id': 1})
        trace_id = result['trace_id']
        nodes = result['scenarios']

        assert result['truncated'] is False
        assert result['node_count'] == len(nodes)
        assert [node['seq'] for node in nodes] == list(range(1, len(nodes) + 1))

        for node in nodes:
            assert node['node_id'] == '{0}:{1}'.format(trace_id, node['seq'])
            assert node['parent_id'] is None
            if node['scenario'] == 'sourcing':
                # sourcing 一次求值拆成 scope / filter / select 三段
                assert node['stage'] in ('scope', 'filter', 'select')
            else:
                assert node['stage'] == STAGE_MAP.get(node['scenario'], 'validate')
            assert isinstance(node['match'], dict)
            assert isinstance(node['match']['matched'], bool)
            assert isinstance(node['match']['conditions'], list)
            assert isinstance(node['output'], dict)
            assert isinstance(node['inputs'], dict)

        assert len({node['node_id'] for node in nodes}) == len(nodes)

    def test_nodes_truncated_when_exceed_limit(self, monkeypatch):
        import meta.core.rule_trace_service as trace_mod

        monkeypatch.setattr(trace_mod, 'MAX_TRACE_NODES', 2)
        result = trace_mod.RuleTraceService().build(
            'sales_order', data={'status': 'draft', 'org_id': 1})

        assert result['truncated'] is True
        assert result['node_count'] == 2
        assert len(result['scenarios']) == 2
        # 截断只影响返回体积：kind_counts 仍按完整求值结果统计
        # sourcing 一场景产出 3 个节点（scope/filter/select），其余场景各 1 个
        assert sum(result['kind_counts'].values()) == len(
            trace_mod.TRACE_SCENARIOS) + 2

    def test_state_transition_match_and_output(self):
        result = self.service.build(
            'sales_order', data={'status': 'draft', 'org_id': 1},
            scenarios=['state_transition'], to_state='submitted',
        )
        node = result['scenarios'][0]

        assert node['decision'] == 'allowed'
        assert node['stage'] == 'status_transition'
        assert node['output'] == {'status': 'submitted'}

        conditions = {item['field']: item for item in node['match']['conditions']}
        assert conditions['from_state']['actual'] == 'draft'
        assert conditions['from_state']['passed'] is True
        # 期望值取状态机声明的全部出边，不硬编码具体迁移列表
        assert 'submitted' in conditions['to_state']['expected']
        assert conditions['to_state']['passed'] is True

    def test_node_scope_and_rule_scope(self):
        result = self.service.build(
            'sales_order', data={'status': 'draft', 'org_id': 1})
        scopes = {'evaluated', 'not_triggered', 'downstream'}
        saw_rules = False

        for node in result['scenarios']:
            # 归属判定在平台层（scope_of），前端不得自行推导
            assert node['scope'] in scopes
            if node['scenario'] == 'doc_flow':
                assert node['scope'] == 'downstream'
            rules = (node.get('detail') or {}).get('rules')
            if isinstance(rules, list):
                saw_rules = True
                for rule in rules:
                    assert rule['scope'] in scopes

        assert saw_rules is True


# ---------------------------------------------------------------------------
# 端到端（共享 app + dev-login）
# ---------------------------------------------------------------------------

class TestRuleCenterEndpoints:
    @classmethod
    def setup_class(cls):
        from meta.tests.conftest import get_shared_app

        _, cls.client = get_shared_app()
        cls.client.get('/api/v1/auth/dev-login?username=admin')

    def test_view_config_ok(self):
        resp = self.client.get('/api/v2/rules/view-config')
        assert resp.status_code == 200

        body = resp.get_json()
        assert body['success'] is True
        # [§4.7 2026-11-21] 页签断言改为集合包含，避免每次加页签都要改精确数量
        tab_ids = [tab['id'] for tab in body['data']['tabs']]
        assert {'validation', 'state_machine', 'reverse_contract'} <= set(tab_ids)
        assert len(tab_ids) == len(set(tab_ids))

    def test_trace_metadata_complete(self):
        """新增渲染语义必须可由 YAML 提供，前端不得回退到硬编码。"""
        resp = self.client.get('/api/v2/rules/view-config')
        assert resp.status_code == 200

        trace = resp.get_json()['data']['trace']
        assert set(trace['scopes']) == {'evaluated', 'not_triggered', 'downstream'}
        assert isinstance(trace['scopes']['evaluated'], dict)
        assert set(trace['factor_keys']) == set(trace['factor_labels'])
        assert set(trace['factor_keys']) == {
            'org_id', 'document_type_id', 'line_type_id', 'item_group_id'}
        assert trace['chain_columns']['candidates']['label']
        assert 'default' in trace['scenario_rules']
        assert trace['scenario_rules']['default']['columns']['rule_id']['label']

    def test_list_rules_ok(self):
        resp = self.client.get('/api/v2/rules?limit=3')
        assert resp.status_code == 200

        body = resp.get_json()
        assert body['success'] is True
        assert body['data']['limit'] == 3
        assert body['data']['not_instrumented'] == list(NOT_INSTRUMENTED)

    def test_unknown_rule_404(self):
        resp = self.client.get('/api/v2/rules/no_such_rule_key')
        assert resp.status_code == 404

        body = resp.get_json()
        assert body['success'] is False
        assert body.get('code') == 'RULE_NOT_FOUND'

    def test_menu_and_permission_seeded(self):
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() == 'sqlite':
            import sqlite3

            from meta.core.db_path import get_meta_db_path

            conn = sqlite3.connect(get_meta_db_path())
        else:
            conn = _tds.connect_compat()
        try:
            menu = conn.execute(
                "SELECT page_type, menu_path FROM menus WHERE menu_code = 'rule-center'"
            ).fetchone()
            perm = conn.execute(
                "SELECT required_permissions FROM menu_permissions "
                "WHERE menu_code = 'rule-center'"
            ).fetchone()
        finally:
            conn.close()

        assert menu == ('rule_center', '/system/rule-center')
        assert perm and 'rule_center:read' in perm[0]


# ----------------------------------------------------------------------
# [§4.7 2026-11-21] 逆向契约只读索引
# ----------------------------------------------------------------------

def test_reverse_contract_is_read_only(service):
    result = service.list_rules(sources=['reverse_contract'], limit=100)

    assert result['items'], '逆向契约应以只读条目出现在规则目录'
    keys = [item['rule_key'] for item in result['items']]
    assert len(keys) == len(set(keys)), 'reverse 键空间必须唯一'
    for item in result['items']:
        assert item['rule_key'].startswith('reverse:')
        assert item['source'] == 'reverse_contract'
        assert item['configurable'] is False
        assert item['publishable'] is False
        assert item['detail']['executor'] == 'service:reverse_policy_service'


def test_reverse_contract_tab_has_no_write_actions(service):
    config = service.get_view_config()
    tabs = {tab['id']: tab for tab in config['tabs']}

    assert 'reverse_contract' in tabs
    actions = tabs['reverse_contract']['actions']
    for forbidden in ('edit', 'publish', 'rollback', 'simulate'):
        assert forbidden not in actions
