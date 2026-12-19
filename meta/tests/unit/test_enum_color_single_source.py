"""T2：枚举颜色唯一真源 = fields[].enum_values[].color。

覆盖两层：
1. schema 静态：enum_type.yaml 不再声明 list.columns[].badge_colors / ui_badge；
2. 接口动态：ui-meta 的 badge_colors 由字段 enum_values 派生，改一处即同步。
"""
from pathlib import Path

import yaml

SCHEMA_PATH = Path(__file__).resolve().parents[2] / 'schemas' / 'enum_type.yaml'


def _load_schema():
    return yaml.safe_load(SCHEMA_PATH.read_text(encoding='utf-8'))


def test_enum_type_schema_has_no_duplicate_color_sources():
    schema = _load_schema()
    assert 'ui_badge' not in schema, 'enum_type.yaml 不应再有 ui_badge.color_map（与 enum_values 冲突）'

    columns = {col['key']: col for col in schema['ui_view_config']['list']['columns']}
    assert 'badge_colors' not in columns['category'], '列表列不应再声明 badge_colors（真源是 enum_values）'
    assert 'badge_colors' not in columns['mutability']

    fields = {f['id']: f for f in schema['fields']}
    assert fields['category']['enum_values'] == [
        {'value': 'system', 'label': '系统', 'color': 'default'},
        {'value': 'business', 'label': '业务', 'color': 'primary'},
    ]


def test_ui_meta_derives_badge_colors_from_enum_values():
    from meta.tests.shared.fixtures import _client_and_headers

    client, headers = _client_and_headers()
    resp = client.get('/api/v1/meta/enum_type/ui-meta', headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)[:300]

    columns = {col['field']: col for col in resp.get_json()['data']['list']['columns']}
    assert columns['category']['badge_colors'] == {'system': 'default', 'business': 'primary'}
    assert columns['mutability']['badge_colors'] == {
        'fulleditable': 'success',
        'extensible': 'warning',
        'locked': 'danger',
    }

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
