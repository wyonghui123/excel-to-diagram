# -*- coding: utf-8 -*-
"""UI 元数据聚合端点测试（4 文件合并）

合并自以下 4 个 integration 测试文件（断言/请求路径/期望值原样保留）：
- test_ui_meta_api.py（T13-5 UI 元数据聚合端点：载荷形状 / partial / 鉴权）
- test_ui_meta_audit_log.py（M1 audit_log 收敛契约）
- test_ui_meta_data_source.py（S8-1 声明式数据源 / 指标 / 动作副作用契约）
- test_ui_meta_task_run.py（M2 task_run 收敛契约）

覆盖 GET /api/v1/meta/<object_type>/ui-meta：
- 载荷形状完整（schema_version/object_type/label/partial/list/detail/form/filters/field_policies/actions）
- 单块构建异常 → partial=True，其余块正常
- 鉴权口径与旧 form-view 一致
- ui-meta.form 与旧 form-view 逐字段一致
- 各对象 data_source / stats / actions 声明与下发一致，非法声明加载期 fail-fast
"""

import os
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.api.integration_module_api import RETRYABLE_STATUSES
from meta.core.yaml_loader import parse_ui_list_view_config

pytestmark = pytest.mark.integration

OBJECT_TYPE = "enum_type"
UI_META_URL = f"/api/v1/meta/{OBJECT_TYPE}/ui-meta"
FORM_VIEW_URL = f"/api/v1/meta/{OBJECT_TYPE}/form-view"

REQUIRED_KEYS = (
    "schema_version", "object_type", "label", "partial",
    "actions", "list", "detail", "form", "filters", "field_policies",
)


@pytest.fixture(scope="module")
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


def _fetch_ui_meta(client):
    resp = client.get(UI_META_URL)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get("success") is True
    return body["data"]


class TestUiMetaShape:
    def test_shape_complete(self, api_client):
        data = _fetch_ui_meta(api_client)
        for key in REQUIRED_KEYS:
            assert key in data, f"缺少字段 {key}"
        assert data["object_type"] == OBJECT_TYPE
        assert data["partial"] is False
        assert isinstance(data["schema_version"], str) and data["schema_version"]
        assert isinstance(data["label"], str) and data["label"]
        assert isinstance(data["list"], dict) and "columns" in data["list"]
        assert isinstance(data["detail"], dict) and "sections" in data["detail"]
        assert isinstance(data["form"], dict) and "fields" in data["form"]
        assert isinstance(data["filters"], list)
        assert isinstance(data["field_policies"], dict)
        assert isinstance(data["actions"], list)

    def test_pii_semantics_delivered_for_object_and_columns(self, api_client):
        """D14-11：对象级 reveal_permission + 列级 pii 声明必须在 ui-meta 下发。"""
        resp = api_client.get('/api/v1/meta/dependent/ui-meta')
        assert resp.status_code == 200, resp.get_data(as_text=True)
        data = resp.get_json()['data']

        assert data['semantics']['pii']['reveal_permission'] == 'dependent:decrypt'
        columns = {col['field']: col for col in data['list']['columns']}
        assert columns['full_name']['pii'] == {'level': 'L3', 'mask': 'name'}
        assert columns['birth_date']['pii'] == {'level': 'L3', 'mask': 'redacted'}

    def test_actions_are_declaration_only(self, api_client):
        """ui-meta 不返回权限判定结果：动作不得携带 enabled 字段。"""
        data = _fetch_ui_meta(api_client)
        for action in data["actions"]:
            assert "enabled" not in action

    def test_form_matches_legacy_form_view(self, api_client):
        legacy_resp = api_client.get(FORM_VIEW_URL)
        assert legacy_resp.status_code == 200
        legacy = legacy_resp.get_json()["data"]
        meta_form = _fetch_ui_meta(api_client)["form"]

        legacy_fields = [fid for section in legacy["sections"] for fid in section["fields"]]
        meta_fields = [field["key"] for field in meta_form["fields"]]
        assert meta_fields == legacy_fields

        assert [s["title"] for s in legacy["sections"]] == [
            s["label"] for s in meta_form["sections"]
        ]
        assert [list(s["fields"]) for s in legacy["sections"]] == [
            list(s["fields"]) for s in meta_form["sections"]
        ]


class TestUiMetaPartial:
    def test_block_failure_sets_partial_true(self, api_client, monkeypatch):
        from meta.api import meta_api

        def _boom(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(meta_api, "_form_block", _boom)
        data = _fetch_ui_meta(api_client)

        assert data["partial"] is True
        assert data["form"] == {"sections": [], "tabs": [], "fields": []}
        # 其余块不受影响
        assert data["object_type"] == OBJECT_TYPE
        assert data["list"]["columns"] or data["list"] == {"columns": [], "actions": []}
        assert isinstance(data["filters"], list)

    def test_unknown_object_type_degrades_gracefully(self, api_client):
        resp = api_client.get("/api/v1/meta/no_such_object/ui-meta")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        data = body["data"]
        assert data["label"] == "no_such_object"


class TestUiMetaAuth:
    def test_auth_same_as_legacy_form_view(self, api_client):
        """鉴权口径与相邻 form-view 一致（同环境下同状态码）。"""
        legacy = api_client.get(FORM_VIEW_URL)
        meta = api_client.get(UI_META_URL)
        assert meta.status_code == legacy.status_code


# ══════════════════════════════════════════════════════════════════
# 合并自 test_ui_meta_audit_log.py（M1 audit_log 收敛契约测试）
# 覆盖 docs/specs/spec-meta-driven-ui-2026-11-16.md §4.8：
# - `audit_log.yaml` 声明 v1 端点 `/api/v1/audit/logs`（items_path=data / total_path=total）；
# - ui-meta 原样下发 data_source / actions / columns；
# - 死列 log_category / log_level 不再出现在列表声明中；
# - 默认视图生效（effective_view=default）。
# ══════════════════════════════════════════════════════════════════

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_SCHEMA_DIR = os.path.join(_TESTS_DIR, '..', '..', 'schemas')
_SCHEMA_FILE_AUDIT_LOG = os.path.join(_SCHEMA_DIR, 'audit_log.yaml')

_EXPECTED_COLUMNS = [
    'id', 'created_at', 'user_name', 'action', 'object_type', 'object_id',
    'field_name', 'old_value', 'new_value', 'ip_address', 'trace_id',
]


def _raw_ui_view_config_audit_log():
    with open(_SCHEMA_FILE_AUDIT_LOG, encoding='utf-8') as handle:
        return yaml.safe_load(handle)['ui_view_config']


def _ui_meta_audit_log(client, object_type='audit_log'):
    resp = client.get(f'/api/v1/meta/{object_type}/ui-meta')
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get('success') is True
    return body['data']


# ── YAML 声明本身 ────────────────────────────────────────────────

def test_yaml_declares_v1_data_source():
    config = _raw_ui_view_config_audit_log()
    assert config['version'] == 2
    data_source = config['list']['data_source']
    assert data_source['url'] == '/api/v1/audit/logs'
    assert data_source['method'] == 'get'
    assert data_source['items_path'] == 'data'
    assert data_source['total_path'] == 'total'
    assert data_source['params_map']['start_date'] == 'created_at_start'
    assert data_source['params_map']['end_date'] == 'created_at_end'


def test_yaml_columns_drop_dead_fields():
    fields = [column['field'] for column in _raw_ui_view_config_audit_log()['list']['columns']]
    assert fields == _EXPECTED_COLUMNS
    assert 'log_category' not in fields
    assert 'log_level' not in fields


def test_yaml_actions_include_export_toolbar():
    actions = {action['id']: action for action in _raw_ui_view_config_audit_log()['list']['actions']}
    # audit_log 非 persistent → 行级动作 fail-closed，只声明工具栏导出（§4.8 A10）
    assert set(actions) == {'export'}
    assert actions['export']['position'] == 'toolbar'


# ── ui-meta 下发 ─────────────────────────────────────────────────

def test_ui_meta_returns_data_source_audit_log(api_client):
    payload = _ui_meta_audit_log(api_client)['list']['data_source']
    assert payload['url'] == '/api/v1/audit/logs'
    assert payload['items_path'] == 'data'
    assert payload['total_path'] == 'total'
    assert payload['params_map']['page_size'] == 'pageSize'


def test_ui_meta_returns_columns_without_dead_fields(api_client):
    columns = _ui_meta_audit_log(api_client)['list']['columns']
    fields = [column['field'] for column in columns]
    assert fields == _EXPECTED_COLUMNS


def test_ui_meta_returns_actions(api_client):
    actions = _ui_meta_audit_log(api_client)['list']['actions']
    assert [action['id'] for action in actions] == ['export']


def test_ui_meta_default_view(api_client):
    meta = _ui_meta_audit_log(api_client)['meta']
    assert meta['effective_view'] == 'default'
    assert isinstance(meta['warnings'], list)


# ══════════════════════════════════════════════════════════════════
# 合并自 test_ui_meta_data_source.py（S8-1 声明式数据源 / 指标 / 动作副作用契约测试）
# 覆盖 docs/specs/plan-integration-p1p2-2026-11-16.md §6.8 S8-1：
# - 三个集成对象在 `list.data_source` 声明数据源，ui-meta 原样下发（含 items/total 点路径）；
# - 未声明的对象下发 null（纯加性，旧对象行为不变）；
# - `list.stats` / `actions[].http` 声明可被解析并下发；
# - 非法声明在加载期 fail-fast（url 前缀 / method / 占位符 / position / dialog / 点路径）；
# - 声明式资源页不注入默认动作（create/export/batch_delete）；
# - 投递重试的 enabled_when 与运行时 RETRYABLE_STATUSES 一致（防漂移）。
# ══════════════════════════════════════════════════════════════════

# 对象 → (YAML 文件名, 预期数据源 url)
_INTEGRATION_RESOURCES = {
    'integration_connection': ('integration_connection.yaml',
                               '/api/v2/integrations/connections'),
    'notification_delivery': ('notification_delivery.yaml',
                              '/api/v2/integrations/deliveries'),
    'import_staging_rows': ('import_staging_rows.yaml',
                            '/api/v2/integrations/imports'),
    'collab_inbound_hold': ('collab_inbound_hold.yaml',
                            '/api/v2/integrations/collab/holds'),
}


def _raw_list(object_type):
    filename = _INTEGRATION_RESOURCES[object_type][0]
    with open(os.path.join(_SCHEMA_DIR, filename), encoding='utf-8') as handle:
        return yaml.safe_load(handle)['ui_view_config']['list']


def _ui_meta_data_source(client, object_type):
    resp = client.get(f'/api/v1/meta/{object_type}/ui-meta')
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get('success') is True
    return body['data']


# ── 声明本身（YAML 单一事实）─────────────────────────────────────────

@pytest.mark.parametrize('object_type', sorted(_INTEGRATION_RESOURCES))
def test_yaml_declares_data_source(object_type):
    data_source = _raw_list(object_type)['data_source']
    assert data_source['url'] == _INTEGRATION_RESOURCES[object_type][1]
    assert data_source['items_path'] == 'data.items'
    assert data_source['total_path'] == 'data.total'
    assert data_source['params_map']['page_size'] == 'pageSize'


def test_delivery_stats_declared():
    stats = _raw_list('notification_delivery')['stats']
    assert stats['url'] == '/api/v2/integrations/deliveries/stats'
    assert stats['items_from'] == 'by_status'


def test_retry_enabled_when_matches_runtime():
    """YAML 的重试守卫不得与运行时 RETRYABLE_STATUSES 漂移。"""
    retry = next(a for a in _raw_list('notification_delivery')['actions']
                 if a['id'] == 'retry')
    assert retry['enabled_when']['field'] == 'status'
    assert list(retry['enabled_when']['in']) == list(RETRYABLE_STATUSES)


# ── ui-meta 下发（声明 → 前端契约）────────────────────────────────────

@pytest.mark.parametrize('object_type', sorted(_INTEGRATION_RESOURCES))
def test_ui_meta_returns_data_source(api_client, object_type):
    payload = _ui_meta_data_source(api_client, object_type)['list']['data_source']
    assert payload == {
        'url': _INTEGRATION_RESOURCES[object_type][1],
        'method': 'get',
        'items_path': 'data.items',
        'total_path': 'data.total',
        'params_map': payload['params_map'],
    }
    assert payload['params_map']['page_size'] == 'pageSize'


def test_ui_meta_returns_stats(api_client):
    stats = _ui_meta_data_source(api_client, 'notification_delivery')['list']['stats']
    assert stats['url'] == '/api/v2/integrations/deliveries/stats'
    assert stats['items_from'] == 'by_status'


def test_ui_meta_returns_stats_metrics(api_client):
    """[N1a] 生产 YAML 的 stats.metrics 必须原样下发，顺序即渲染顺序。"""
    stats = _ui_meta_data_source(api_client, 'notification_delivery')['list']['stats']
    metrics = stats['metrics']
    assert [m['key'] for m in metrics] == [
        'retry_exhausted', 'total', 'retryable', 'avg_latency_ms',
    ]
    assert metrics[0] == {
        'key': 'retry_exhausted', 'label': '重试耗尽', 'placement': 'card',
        'title': 'status=failed 且无下次重试：重试预算已耗尽（终态）',
    }
    assert metrics[1]['suffix'] == ' 条'
    assert metrics[3]['suffix'] == 'ms'


def test_ui_meta_returns_action_http(api_client):
    actions = _ui_meta_data_source(api_client, 'integration_connection')['list']['actions']
    by_id = {action['id']: action for action in actions}

    delete = by_id['delete']
    assert delete['position'] == 'row'
    assert delete['http'] == {
        'method': 'delete',
        'url': '/api/v2/integrations/connections/{row.code}',
    }
    assert delete['refresh'] is True
    assert delete['confirm'].startswith('删除连接')

    create = by_id['create']
    assert create['dialog'] == 'form'
    assert create['http']['method'] == 'post'


def test_ui_meta_action_list_is_declaration_only(api_client):
    """声明式资源页不得被注入默认动作（create/export/batch_delete）。"""
    actions = _ui_meta_data_source(api_client, 'notification_delivery')['list']['actions']
    assert [action['id'] for action in actions] == ['retry']


def test_non_resource_object_returns_null(api_client):
    """未声明 data_source 的对象保持旧行为：下发 null。"""
    payload = _ui_meta_data_source(api_client, 'enum_type')['list']
    assert payload['data_source'] is None
    assert payload['stats'] is None


# ── 加载期校验（fail-fast，不静默降级）───────────────────────────────

def _parse(list_data):
    return parse_ui_list_view_config({'data_source': {'url': '/api/v2/x'},
                                      **list_data})


def test_parse_normalizes_declarations():
    config = _parse({
        'data_source': {'url': '/api/v2/x', 'method': 'GET',
                        'params_map': {'page_size': 'pageSize'}},
        'actions': [{'id': 'run'},
                    {'id': 'rm', 'position': 'row', 'dialog': 'form',
                     'http': {'method': 'DELETE', 'url': '/api/v2/x/{id}'},
                     'refresh': 1}],
    })
    assert config.data_source['method'] == 'get'
    assert config.actions[0] == {'id': 'run', 'position': 'toolbar', 'dialog': 'none'}
    assert config.actions[1]['http']['method'] == 'delete'
    assert config.actions[1]['refresh'] is True


@pytest.mark.parametrize('list_data, fragment', [
    ({'data_source': {'url': '/v2/x'}}, 'url 必须以 /api/ 开头'),
    ({'data_source': {'url': '/api/v2/x', 'method': 'patch'}}, 'method'),
    ({'data_source': {'url': '/api/v2/x', 'items_path': 'data..items'}}, '点路径'),
    ({'data_source': {'url': '/api/v2/x', 'params_map': ['page']}}, 'params_map'),
    ({'actions': [{'id': 'x', 'position': 'menu'}]}, 'position'),
    ({'actions': [{'id': 'x', 'dialog': 'wizard'}]}, 'dialog'),
    ({'actions': [{'position': 'row'}]}, '缺少 id'),
    ({'actions': [{'id': 'x', 'http': {'url': '/api/v2/x/{row.code!}'}}]},
     '占位符'),
    ({'actions': [{'id': 'x', 'http': {'url': '/api/v2/x/{foo}'}}]}, '占位符'),
    ({'actions': [{'id': 'x', 'http': {'method': 'get', 'url': '/api/v2/x'},
                   'enabled_when': {'field': 'status'}}]}, 'enabled_when.in'),
])
def test_invalid_declarations_fail_fast(list_data, fragment):
    with pytest.raises(ValueError) as excinfo:
        _parse(list_data)
    assert fragment in str(excinfo.value)


def test_no_data_source_keeps_legacy_actions():
    """未声明 data_source 时 actions 原样透传（不被新校验改写）。"""
    legacy = [{'id': 'create', 'label': '新建', 'position': 'batch'}]
    config = parse_ui_list_view_config({'actions': legacy})
    assert config.actions == legacy
    assert config.data_source == {}
    assert config.stats == {}


def test_resource_page_skips_default_actions():
    """声明式资源页的动作完全由 YAML 拥有，不注入 create / batch_delete。"""
    from types import SimpleNamespace

    from meta.core.models_ui_config import UIListViewConfig
    from meta.services.view_config_service import view_config_service

    config = UIListViewConfig(
        actions=[{'id': 'retry'}],
        data_source={'url': '/api/v2/integrations/deliveries'},
    )
    view_config_service._merge_default_actions(
        config, SimpleNamespace(persistent=True))
    assert config.actions == [{'id': 'retry'}]
    assert config.batch_actions == []


# ══════════════════════════════════════════════════════════════════
# 合并自 test_ui_meta_task_run.py（M2 task_run 收敛契约测试）
# 覆盖 docs/specs/spec-meta-driven-ui-2026-11-16.md §4.9：
# - `task_run.yaml` 声明 `/api/v2/jobs/runs`（items_path=items / total_path=total）；
# - ui-meta 原样下发 data_source（含 params_map）与 actions（cancel → retry）；
# - 动作 enabled_when 与后端 capabilities 同源。
# ══════════════════════════════════════════════════════════════════

_SCHEMA_FILE_TASK_RUN = os.path.join(_TESTS_DIR, '..', '..', 'schemas', 'task_run.yaml')

_CANCEL_STATUSES = ['pending', 'claimed', 'running']
_RETRY_STATUSES = ['failed', 'dead', 'cancelled']


def _raw_ui_view_config_task_run():
    with open(_SCHEMA_FILE_TASK_RUN, encoding='utf-8') as handle:
        return yaml.safe_load(handle)['ui_view_config']


def _ui_meta_task_run(client, object_type='task_run'):
    resp = client.get(f'/api/v1/meta/{object_type}/ui-meta')
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get('success') is True
    return body['data']


# ── YAML 声明本身 ────────────────────────────────────────────────

def test_yaml_declares_v2_runs_data_source():
    data_source = _raw_ui_view_config_task_run()['list']['data_source']
    assert data_source['url'] == '/api/v2/jobs/runs'
    assert data_source['method'] == 'get'
    assert data_source['items_path'] == 'items'
    assert data_source['total_path'] == 'total'
    for key in ('page', 'page_size', 'job_code', 'status', 'source', 'from', 'to'):
        assert key in data_source['params_map']


def test_yaml_actions_cancel_then_retry():
    actions = _raw_ui_view_config_task_run()['list']['actions']
    assert [action['id'] for action in actions] == ['cancel', 'retry']
    cancel, retry = actions
    assert cancel['http']['url'] == '/api/v2/jobs/runs/{row.id}/cancel'
    assert retry['http']['url'] == '/api/v2/jobs/runs/{row.id}/retry'
    assert cancel['enabled_when']['in'] == _CANCEL_STATUSES
    assert retry['enabled_when']['in'] == _RETRY_STATUSES


# ── ui-meta 下发 ─────────────────────────────────────────────────

def test_ui_meta_returns_data_source_task_run(api_client):
    payload = _ui_meta_task_run(api_client)['list']['data_source']
    assert payload['url'] == '/api/v2/jobs/runs'
    assert payload['items_path'] == 'items'
    assert payload['total_path'] == 'total'
    assert payload['params_map']['job_code'] == 'job_code'


def test_ui_meta_returns_actions_task_run(api_client):
    actions = _ui_meta_task_run(api_client)['list']['actions']
    assert [action['id'] for action in actions] == ['cancel', 'retry']
    assert all(action['position'] == 'row' for action in actions)
    assert actions[0]['enabled_when']['in'] == _CANCEL_STATUSES
    assert actions[1]['enabled_when']['in'] == _RETRY_STATUSES
    assert actions[0]['success_message'] == '已提交取消'


def test_ui_meta_columns_unchanged(api_client):
    fields = [column['field'] for column in _ui_meta_task_run(api_client)['list']['columns']]
    assert fields == [
        'status', 'job_id', 'attempt', 'worker_id',
        'duration_ms', 'error', 'created_at',
    ]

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
