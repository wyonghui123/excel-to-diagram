# -*- coding: utf-8 -*-
"""M0：ui_meta 单元测试合集。

合并自：
- test_ui_meta_variants.py：YAML v1.1 variants 合并契约测试（spec-meta-driven-ui §4.7.4）
- test_ui_meta_conditions.py：ui-meta 条件可见性 / 降级 warning / explain 契约测试
"""

import pytest

from meta.api.meta_api import (
    _action_to_dict, _detail_block, _filters_block, _list_column_dict, _validate_condition)
from meta.core.models_ui_config import (
    UIDetailFacet, UIDetailViewConfig, UIFilterDefinition, UIFilterViewConfig,
    UIListViewColumn, UIListViewConfig, UIViewConfig)
from meta.core.ui_config.variant_merge import apply_variant, merge_patch

pytestmark = pytest.mark.unit


def _base_config() -> UIViewConfig:
    return UIViewConfig(
        version=2,
        list=UIListViewConfig(
            columns=[UIListViewColumn(key='code', title='编号')],
            actions=[{'id': 'create', 'label': '新建', 'position': 'toolbar'}],
        ),
        variants={
            'docs': {
                'title': '单据列表',
                'list': {
                    'columns': [
                        {'key': 'code', 'title': '编号'},
                        {'key': 'status', 'title': '状态'},
                    ],
                },
            },
        },
    )


def test_merge_patch_array_uses_stable_key():
    merged, warnings = merge_patch(
        {'list': {'columns': [{'key': 'a', 'title': 'A'}, {'key': 'b', 'title': 'B'}]}},
        {'list': {'columns': [{'key': 'a', 'title': 'A2'}, {'key': 'c', 'title': 'C'}]}},
    )
    assert [item['key'] for item in merged['list']['columns']] == ['a', 'b', 'c']
    assert merged['list']['columns'][0]['title'] == 'A2'
    assert warnings == []


def test_merge_patch_remove_item():
    merged, _ = merge_patch(
        {'list': {'actions': [{'id': 'a'}, {'id': 'b'}]}},
        {'list': {'actions': [{'id': 'a', '_remove': True}]}},
    )
    assert merged['list']['actions'] == [{'id': 'b'}]


def test_merge_patch_rejects_nested_variants():
    merged, warnings = merge_patch({}, {'variants': {'x': {}}})
    assert 'variants' not in merged
    assert warnings and 'variants' in warnings[0]


def test_apply_variant_merges_columns_and_title():
    base = _base_config()
    config, warnings = apply_variant(base, base.variants['docs'])
    assert warnings == []
    assert config.version == 2
    assert config.variants == {}
    assert [column.key for column in config.list.columns] == ['code', 'status']
    assert config.list.columns[0].title == '编号'
    assert config.list.title == '单据列表'
    # 基础配置不被就地修改
    assert [column.key for column in base.list.columns] == ['code']


def test_apply_variant_keeps_base_actions():
    base = _base_config()
    config, _ = apply_variant(base, base.variants['docs'])
    assert config.list.actions[0]['id'] == 'create'


class _Field:
    def __init__(self, field_id):
        self.id = field_id
        self.name = field_id
        self.ui = None
        self.enum_values = []


_FIELD_MAP = {'status': _Field('status'), 'code': _Field('code')}


def test_validate_condition_accepts_closed_grammar():
    assert _validate_condition({'field': 'status', 'in': ['draft', 'submitted']}, _FIELD_MAP) == ''
    assert _validate_condition({'field': 'status', 'equals': 'draft'}, _FIELD_MAP) == ''
    assert _validate_condition({'field': 'status', 'not_empty': True}, _FIELD_MAP) == ''


@pytest.mark.parametrize('condition, code', [
    ({'field': 'status', 'in': []}, 'UNKNOWN_CONDITION'),
    ({'field': 'status', 'equals': 'x', 'in': ['x']}, 'UNKNOWN_CONDITION'),
    ({'field': 'status', 'and': [{'field': 'code'}]}, 'UNKNOWN_CONDITION'),
    ({'field': 'nope', 'equals': 'x'}, 'UNKNOWN_FIELD'),
])
def test_validate_condition_rejects_unknown_forms(condition, code):
    assert _validate_condition(condition, _FIELD_MAP) == code


def test_column_visible_when_passthrough_and_degrade():
    warnings = []
    valid = _list_column_dict(
        UIListViewColumn(key='status', visible_when={'field': 'status', 'equals': 'draft'}),
        _FIELD_MAP, warnings)
    assert valid['visible_when'] == {'field': 'status', 'equals': 'draft'}
    assert warnings == []

    invalid = _list_column_dict(
        UIListViewColumn(key='status', visible_when={'field': 'status', 'and': []}),
        _FIELD_MAP, warnings)
    assert 'visible_when' not in invalid
    assert warnings[-1]['code'] == 'UNKNOWN_CONDITION'


def test_column_without_declaration_keeps_payload_shape():
    payload = _list_column_dict(UIListViewColumn(key='code'), _FIELD_MAP, [])
    assert 'visible_when' not in payload
    assert 'roles' not in payload
    # [13.10 B2] 未声明 criticality ⇒ 键不出现（存量 payload 逐字不变）
    assert 'criticality' not in payload


def test_column_criticality_passthrough_and_degrade():
    warnings = []
    valid = _list_column_dict(
        UIListViewColumn(key='status', criticality={
            'when': {'field': 'status', 'equals': 'failed'}, 'style': 'danger'}),
        _FIELD_MAP, warnings)
    assert valid['criticality'] == {'when': {'field': 'status', 'equals': 'failed'},
                                    'style': 'danger'}
    assert warnings == []

    bad_style = _list_column_dict(
        UIListViewColumn(key='status', criticality={
            'when': {'field': 'status', 'equals': 'failed'}, 'style': 'blink'}),
        _FIELD_MAP, warnings)
    assert 'criticality' not in bad_style
    assert warnings[-1]['code'] == 'UNKNOWN_STYLE'

    bad_condition = _list_column_dict(
        UIListViewColumn(key='status', criticality={
            'when': {'field': 'status', 'and': []}, 'style': 'warning'}),
        _FIELD_MAP, warnings)
    assert 'criticality' not in bad_condition
    assert warnings[-1]['code'] == 'UNKNOWN_CONDITION'

    extra_key = _list_column_dict(
        UIListViewColumn(key='status', criticality={
            'when': {'field': 'status', 'equals': 'failed'}, 'style': 'warning',
            'icon': 'x'}),
        _FIELD_MAP, warnings)
    assert 'criticality' not in extra_key


# ---------------------------------------------------------------- [13.10 B1]
class _StubUI:
    def __init__(self, visible_when=None, readonly_when=None, required_when=None):
        self.options = []
        self.visible_when = visible_when
        self.readonly_when = readonly_when
        self.required_when = required_when


class _StubField:
    def __init__(self, field_id, ui):
        self.id = field_id
        self.name = field_id
        self.ui = ui


class _StubMeta:
    def __init__(self, fields):
        self.fields = fields


class _StubViewConfig:
    def __init__(self, detail):
        self.detail = detail


def test_field_conditions_legacy_string_passthrough_and_closed_grammar():
    from meta.api.meta_api import _field_conditions
    from meta.core.models_ui_config import UIDetailFacet, UIDetailViewConfig

    ui = _StubUI(
        visible_when="status == 'DRAFT'",
        readonly_when={'field': 'status', 'equals': 'APPROVED'},
        required_when={'field': 'code', 'not_empty': True},
    )
    states = _field_conditions(ui, 'code', _FIELD_MAP, [], 'form.fields.code')
    # legacy 字符串原样透传（不迁移、不改写）
    assert states['visible_when'] == "status == 'DRAFT'"
    assert states['readonly_when'] == {'field': 'status', 'equals': 'APPROVED'}
    assert states['required_when'] == {'field': 'code', 'not_empty': True}

    warnings = []
    bad = _field_conditions(
        _StubUI(required_when={'field': 'code', 'and': []}), 'code',
        _FIELD_MAP, warnings, 'form.fields.code')
    assert 'required_when' not in bad
    assert warnings[-1]['code'] == 'UNKNOWN_CONDITION'

    unknown = _field_conditions(
        _StubUI(readonly_when={'field': 'no_such_field', 'equals': 1}), 'code',
        _FIELD_MAP, warnings, 'form.fields.code')
    assert 'readonly_when' not in unknown
    assert warnings[-1]['code'] == 'UNKNOWN_FIELD'

    # 空声明 ⇒ 空 dict（调用方不写键，payload 逐字不变）
    assert _field_conditions(_StubUI(), 'code', _FIELD_MAP, [], 'x') == {}


def test_detail_block_emits_field_states_only_when_declared():
    from meta.api.meta_api import _detail_block
    from meta.core.models_ui_config import UIDetailFacet, UIDetailViewConfig

    clean = _detail_block(
        _StubViewConfig(UIDetailViewConfig(
            facets=[UIDetailFacet(title='s', fields=['code'])])),
        _StubMeta([_StubField('code', _StubUI())]))
    assert 'field_states' not in clean['sections'][0]

    aged = _detail_block(
        _StubViewConfig(UIDetailViewConfig(
            facets=[UIDetailFacet(title='s', fields=['code'])])),
        _StubMeta([_StubField('code', _StubUI(
            readonly_when={'field': 'code', 'equals': 'CLOSED'}))]))
    assert aged['sections'][0]['field_states'] == {
        'code': {'readonly_when': {'field': 'code', 'equals': 'CLOSED'}}}


def test_action_visible_when_and_roles_degrade():
    warnings = []
    payload = _action_to_dict(
        {'id': 'retry', 'visible_when': {'field': 'status', 'and': []}, 'roles': 'admin'},
        _FIELD_MAP, warnings)
    assert 'visible_when' not in payload
    assert 'roles' not in payload
    assert {warning['code'] for warning in warnings} == {'UNKNOWN_CONDITION'}


def test_action_visible_when_valid_passthrough():
    payload = _action_to_dict(
        {'id': 'retry', 'visible_when': {'field': 'status', 'in': ['failed']},
         'roles': ['admin']},
        _FIELD_MAP, [])
    assert payload['visible_when'] == {'field': 'status', 'in': ['failed']}
    assert payload['roles'] == ['admin']


def test_detail_block_carries_field_labels_override_and_custom_fetcher():
    """13.9：分区级 field_labels 覆盖非本对象字段标签；customFetcher 随分区下发。"""
    config = UIViewConfig(detail=UIDetailViewConfig(facets=[
        UIDetailFacet(
            title='头部', key='demo_header', label='头部', fields=['code', 'derived_total'],
            field_labels={'derived_total': '派生合计'},
        ),
        UIDetailFacet(
            title='影响', key='demo_impact', label='影响', customFetcher='demo_impact',
            fields=['ext_qty'], field_labels={'ext_qty': '外部数量'},
        ),
    ]))

    class _Meta:
        fields = [_Field('code')]

    sections = _detail_block(config, _Meta())['sections']
    header, impact = sections
    # 本对象字段仍取 fields[].name；派生字段走声明覆盖
    assert header['field_labels'] == {'code': 'code', 'derived_total': '派生合计'}
    assert header['customFetcher'] == ''
    assert impact['customFetcher'] == 'demo_impact'
    assert impact['field_labels'] == {'ext_qty': '外部数量'}


def test_ui_meta_explain_reports_sources(api_client):
    resp = api_client.get(
        '/api/v1/meta/notification_delivery/ui-meta?explain=1')
    assert resp.status_code == 200
    meta = resp.get_json()['data']['meta']
    assert meta['effective_view'] == 'default'
    assert isinstance(meta['warnings'], list)
    sources = meta['sources']
    assert sources and sources[0]['key'] == 'ui_view_config'
    assert sources[0]['file'].endswith('notification_delivery.yaml')
    assert sources[0]['line'] > 0


def test_ui_meta_unknown_view_falls_back(api_client):
    resp = api_client.get('/api/v1/meta/notification_delivery/ui-meta?view=__nope__')
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['meta']['effective_view'] == 'default'
    assert data['meta']['warnings'][0]['code'] == 'UNKNOWN_VIEW'


# ---------------------------------------------------------------- [13.10 B4]
class _StubFilterConfig:
    def __init__(self, filters):
        self.filter = UIFilterViewConfig(filters=filters)


def _filter_payload(options_source):
    filter_def = UIFilterDefinition(key='status', title='状态', type='select',
                                    options_source=options_source)
    return _filters_block(_StubFilterConfig([filter_def]), _StubMeta([]))


def test_filter_options_source_passthrough_with_defaults():
    payload = _filter_payload({'type': 'api', 'url': '/api/v2/bo/status/'})
    assert payload[0]['options_source'] == {
        'type': 'api',
        'url': '/api/v2/bo/status/',
        'label_field': 'label',
        'value_field': 'value',
        'ttl_ms': 300000,
    }


def test_filter_options_source_absent_when_undeclared():
    payload = _filter_payload(None)
    assert 'options_source' not in payload[0]


@pytest.mark.parametrize('source', [
    {'type': 'api', 'url': 'https://evil.example.com/options'},  # 外链
    {'type': 'api', 'url': '//evil.example.com/options'},        # 协议相对
    {'type': 'graphql', 'url': '/api/x'},                        # 不支持的 type
    {'url': '/api/x'},                                           # 缺 type
    {'type': 'api', 'url': '/api/x', 'extra': 1},                # 多余键
    {'type': 'api', 'url': '/api/x', 'label_field': ''},         # 空字段名
    {'type': 'api', 'url': 'api/x'},                             # 非站内路径
])
def test_filter_options_source_invalid_is_dropped_with_warning(source):
    warnings = []
    payload = _filters_block(
        _StubFilterConfig([UIFilterDefinition(key='status', options_source=source)]),
        _StubMeta([]), warnings)
    assert 'options_source' not in payload[0]
    assert warnings and warnings[0]['code'] == 'INVALID_OPTIONS_SOURCE'


@pytest.mark.parametrize('ttl,expected', [
    ('abc', 300000),      # 非数字 → 默认
    (True, 300000),       # bool 不作数字
    (10, 1000),           # 下界夹取
    (999999999, 3600000),  # 上界夹取
])
def test_filter_options_source_ttl_fallback_and_clamp(ttl, expected):
    payload = _filter_payload({'type': 'api', 'url': '/api/x', 'ttl_ms': ttl})
    assert payload[0]['options_source']['ttl_ms'] == expected


def test_enum_type_version_filter_yaml_declares_dynamic_options():
    """[13.10 B4 试点] 生产 YAML 的真实筛选字段 → 归一后 payload 逐键符合契约。"""
    from pathlib import Path

    import yaml

    schema = Path(__file__).resolve().parents[2] / 'schemas' / 'enum_type.yaml'
    raw = yaml.safe_load(schema.read_text(encoding='utf-8'))
    filters = raw['ui_view_config']['filter']['filters']
    version = next(item for item in filters if item.get('key') == 'version_id')

    payload = _filters_block(
        _StubFilterConfig([UIFilterDefinition(
            key='version_id', type='select',
            options_source=version.get('options_source'))]),
        _StubMeta([]))

    assert payload[0]['options_source'] == {
        'type': 'api',
        'url': '/api/v2/bo/version/',
        'label_field': 'name',
        'value_field': 'id',
        'ttl_ms': 300000,
    }


def test_list_column_passes_renderer():
    """[N2] 列声明 renderer 时透传；未声明时 payload 不含该键（零回归）。"""
    from types import SimpleNamespace
    from meta.api.meta_api import _list_column_dict

    def _col(**extra):
        base = dict(
            key='progress', title='进度', width=120, position=0, importance=1,
            sortable=False, filterable=False, filter_type='', filter_options=[],
            filter_placeholder='', enum_type='', enum_values=[], field_type='',
            api_param_key='', format='', hidden_in_list=False, computed=False,
        )
        base.update(extra)
        return SimpleNamespace(**base)

    payload = _list_column_dict(_col(renderer='progress', renderer_options={'max': 50}), {})
    assert payload['renderer'] == 'progress'
    assert payload['renderer_options'] == {'max': 50}

    legacy = _list_column_dict(_col(), {})
    assert 'renderer' not in legacy
    assert 'renderer_options' not in legacy


def test_resolve_variant_by_role():
    """[N3a] 角色→变体解析：roles 空命中全部、交集命中、priority 优先、同值取声明顺序。"""
    from meta.core.ui_config.variant_merge import resolve_variant_by_role

    access = {
        'sales_view': {'roles': ['sales'], 'priority': 5},
        'finance_view': {'roles': ['finance', 'admin'], 'priority': 10},
        'common_view': {'roles': [], 'priority': 0},
    }
    assert resolve_variant_by_role(access, ['sales']) == 'sales_view'
    assert resolve_variant_by_role(access, ['finance']) == 'finance_view'
    assert resolve_variant_by_role(access, ['ADMIN']) == 'finance_view'
    assert resolve_variant_by_role(access, ['guest']) == 'common_view'
    assert resolve_variant_by_role(access, []) == 'common_view'
    assert resolve_variant_by_role({}, ['sales']) is None
    tie = {'a': {'roles': ['x'], 'priority': 1}, 'b': {'roles': ['x'], 'priority': 1}}
    assert resolve_variant_by_role(tie, ['x']) == 'a'


def test_parse_variant_access_keeps_valid_and_drops_invalid():
    """[N3a] variant_access 只保留已声明变体；roles 归一为小写、非法项丢弃。"""
    from meta.core.yaml_loader import parse_ui_view_config

    config = parse_ui_view_config({
        'version': 2,
        'variants': {'sales_view': {'list': {'title': '销售'}}, 'finance_view': {}},
        'variant_access': {
            'sales_view': {'roles': ['Sales ', 'ADMIN'], 'priority': 3},
            'finance_view': {'roles': 'admin'},
            'ghost_view': {'roles': ['admin']},
        },
    })
    assert config.variant_access == {
        'sales_view': {'roles': ['sales', 'admin'], 'priority': 3},
    }


def test_variant_index_only_when_declared():
    """[N3b] variant_access 索引：未声明不出键；声明后归一 roles/priority。"""
    from types import SimpleNamespace
    from meta.api.meta_api import _variant_index

    assert _variant_index(None) == {}
    assert _variant_index(SimpleNamespace()) == {}
    assert _variant_index(SimpleNamespace(
        ui_view_config=SimpleNamespace(variant_access={}))) == {}

    meta = SimpleNamespace(ui_view_config=SimpleNamespace(variant_access={
        'finance_view': {'roles': ['finance'], 'priority': 10},
        'broken': 'not-a-dict',
        'odd_priority': {'roles': [], 'priority': 'high'},
    }))
    assert _variant_index(meta) == {
        'finance_view': {'roles': ['finance'], 'priority': 10},
        'odd_priority': {'roles': [], 'priority': 0},
    }


def test_notification_delivery_variant_pilot():
    """[N3d] 试点对象：admin 命中 ops_triage，其余角色不命中；合并只影响变体视图。"""
    from pathlib import Path
    import yaml
    from meta.core.yaml_loader import parse_ui_view_config
    from meta.core.ui_config.variant_merge import apply_variant, resolve_variant_by_role

    schema = Path(__file__).resolve().parents[2] / 'schemas' / 'notification_delivery.yaml'
    raw = yaml.safe_load(schema.read_text(encoding='utf-8'))
    cfg = parse_ui_view_config(raw['ui_view_config'])

    assert cfg.version == 2
    assert 'ops_triage' in cfg.variants
    assert resolve_variant_by_role(cfg.variant_access, ['admin']) == 'ops_triage'
    assert resolve_variant_by_role(cfg.variant_access, ['sales']) is None

    base_fields = [col.key for col in cfg.list.columns]
    assert 'target' in base_fields

    merged, _warnings = apply_variant(cfg, cfg.variants['ops_triage'])
    merged_fields = [col.key for col in merged.list.columns]
    assert 'target' not in merged_fields
    # 追加列保持声明顺序（合并语义：新键追加到末尾，已存在键原位更新）
    assert merged_fields.index('status') < merged_fields.index('attempts') \
        < merged_fields.index('next_retry_at')
    assert merged.list.title == '通知投递（排障）'
    # 基础视图未被就地修改
    assert [col.key for col in cfg.list.columns] == base_fields


@pytest.fixture(scope='module')
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
