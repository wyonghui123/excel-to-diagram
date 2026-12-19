# -*- coding: utf-8 -*-
"""S4 契约：签署域 ui-meta 与后端单一事实源对齐。

覆盖（plan-signature-ui-impl-2026-12-03 §5）：
- 5 个签署对象 ui-meta 均 200，列 label 完整
- 枚举列 badge_colors 与 enum_values 同源（前端禁止自查色值）
- 服务商能力候选值与 constants.PROVIDER_CAPABILITIES parity
"""

import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.services.signature import constants as C  # noqa: E402

pytestmark = pytest.mark.integration

OBJECT_TYPES = (
    'signature_request',
    'signature_task',
    'signature_participant',
    'signature_document',
    'signature_event',
    'signature_provider',
)

#: 前端徽标只接受 Element Plus 五种语义色（columnUtils.optionBadgeType 同口径）
BADGE_COLORS = {'primary', 'success', 'info', 'warning', 'danger'}


@pytest.fixture(scope='module')
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


def _ui_meta(client, object_type):
    resp = client.get('/api/v1/meta/%s/ui-meta' % object_type)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get('success') is True
    return body['data']


@pytest.mark.parametrize('object_type', OBJECT_TYPES)
def test_ui_meta_columns_have_label_and_enum_consistency(api_client, object_type):
    data = _ui_meta(api_client, object_type)
    assert data['object_type'] == object_type

    columns = data['list']['columns']
    assert columns, '%s 缺少列表列定义' % object_type
    for col in columns:
        assert col['label'], '%s.%s 缺少 label' % (object_type, col['field'])

    for col in columns:
        options = col['enum_values']
        if not options:
            continue
        values = {str(opt['value']) for opt in options}
        assert all(opt.get('label') for opt in options), col['field']
        # 徽标色必须挂在枚举值上，且只使用前端可识别的语义色
        assert set(col['badge_colors']) <= values, col['field']
        assert set(col['badge_colors'].values()) <= BADGE_COLORS, col['field']
        colored = {str(opt['value']) for opt in options if opt.get('color')}
        assert colored <= set(col['badge_colors']), col['field']


def test_request_status_badges_cover_all_states(api_client):
    data = _ui_meta(api_client, 'signature_request')
    status_col = next(
        col for col in data['list']['columns'] if col['field'] == 'status')
    labels = {opt['label'] for opt in status_col['enum_values']}
    assert len(labels) == len(status_col['enum_values'])
    # [9f9a3ae0] 列表接口不支持表头筛选，signature_request 10 列统一 filterable=false，
    # 筛选入口在页面顶部筛选卡；此处只守「不得出现伪筛选」，徽标覆盖见下一条。
    assert status_col['filterable'] is False
    assert set(status_col['badge_colors']) == {
        str(opt['value']) for opt in status_col['enum_values']}


def test_detail_sections_non_empty(api_client):
    data = _ui_meta(api_client, 'signature_request')
    sections = data['detail']['sections']
    assert sections, 'signature_request 缺少详情分组'
    for section in sections:
        assert section['label']
        assert section['fields']


def test_provider_capability_enum_matches_constants():
    """能力候选值（schema 声明）必须与 constants.PROVIDER_CAPABILITIES 一致。"""
    import yaml

    schema_path = os.path.join(_PROJECT_ROOT, 'schemas', 'signature_provider.yaml')
    with open(schema_path, encoding='utf-8') as handle:
        schema = yaml.safe_load(handle)
    field = next(
        item for item in schema['fields'] if item['id'] == 'capabilities_json')
    assert {opt['value'] for opt in field['ui']['options']} == set(C.PROVIDER_CAPABILITIES)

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
