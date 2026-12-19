# -*- coding: utf-8 -*-
"""[B2 §5.3 ②③ 2026-12-14] list.views（看板/日历）契约测试。

覆盖 spec-list-views-board-calendar §6：
- A-1：未声明 views 的对象 payload 不出现该键（前端零变化）；
- A-9：招聘 job_application（看板）/ interview（日历）声明正确；
- A-11：views 中出现的动作 / 列 / 筛选 / 枚举全部引用既有元数据。
"""

from pathlib import Path

import pytest
import yaml

from meta.core.yaml_loader import parse_ui_list_view_config

pytestmark = pytest.mark.unit

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


def _raw(bo):
    return yaml.safe_load((SCHEMA_DIR / ('%s.yaml' % bo)).read_text(encoding='utf-8'))


def _list_raw(bo):
    return (_raw(bo).get('ui_view_config') or {}).get('list') or {}


@pytest.fixture(scope='module')
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


def _ui_meta(client, bo):
    resp = client.get('/api/v1/meta/%s/ui-meta' % bo)
    assert resp.status_code == 200
    return resp.get_json()['data']


# ---------------------------------------------------------------- A-1
def test_views_key_absent_when_undeclared(api_client):
    data = _ui_meta(api_client, 'user')
    assert 'views' not in (data.get('list') or {})


# ---------------------------------------------------------------- A-9
def test_job_application_board_views_payload(api_client):
    views = _ui_meta(api_client, 'job_application')['list']['views']
    assert views['default'] == 'board'
    assert views['enabled'] == ['table', 'board']
    board = views['board']
    assert board['group_field'] == 'stage'
    assert board['card_fields'] == [
        'candidate_id', 'requisition_id', 'applied_at', 'stage_entered_at']
    assert board['collapsed_columns'] == ['REJECTED', 'WITHDRAWN']
    move = board['move']
    assert move['action'] == 'move_stage'
    assert move['action_ref'] == 'job_application.move_stage'
    # move_field / id_field 由 action input_schema 派生，不在 YAML 二次定义
    assert move['field'] == 'to_stage'
    assert move['id_field'] == 'application_ids'


def test_interview_calendar_views_payload(api_client):
    views = _ui_meta(api_client, 'interview')['list']['views']
    assert views['default'] == 'calendar'
    assert views['enabled'] == ['table', 'calendar']
    calendar = views['calendar']
    assert calendar['date_field'] == 'scheduled_start'
    assert calendar['end_field'] == 'scheduled_end'
    assert calendar['title_field'] == 'application_id'
    assert calendar['default_view'] == 'month'
    assert calendar['filter_fields'] == ['interviewer_id']


# ---------------------------------------------------------------- A-11
def _list_column_keys(lst):
    return {(item.get('key') or item.get('field')) for item in lst.get('columns') or []}


def test_job_application_board_references_existing_metadata():
    raw = _raw('job_application')
    lst = _list_raw('job_application')
    board = lst['views']['board']
    action_ids = {item.get('id') for item in lst.get('actions') or []}
    action_refs = {item.get('action_ref') for item in raw.get('action_runtime') or []}
    action_by_id = {item.get('id'): item for item in lst.get('actions') or []}

    # 列 / 折叠值 / 动作全部引用既有声明
    assert set(board['card_fields']) <= _list_column_keys(lst)
    assert board['move_action'] in action_ids
    assert action_by_id[board['move_action']]['action'] in action_refs

    stage = next(f for f in raw['fields'] if f.get('id') == board['group_field'])
    enum_values = {opt['value'] for opt in stage['enum_values']}
    assert set(board['collapsed_columns']) <= enum_values
    # 列顺序 SSOT：YAML 未声明 column_order，列顺序完全取枚举定义
    assert 'column_order' not in board


def test_interview_calendar_references_existing_filter_column():
    lst = _list_raw('interview')
    calendar = lst['views']['calendar']
    filterable = {(item.get('key') or item.get('field'))
                  for item in lst.get('columns') or [] if item.get('filterable') is True}
    assert set(calendar['filter_fields']) <= filterable
    field_types = {f.get('id'): f.get('type') for f in _raw('interview')['fields']}
    assert field_types[calendar['date_field']] == 'datetime'
    assert field_types[calendar['end_field']] == 'datetime'


# ---------------------------------------------------------------- 加载期降级
def test_parse_views_degrades_invalid_types_without_raising():
    config = parse_ui_list_view_config({
        'columns': [{'field': 'status'}],
        'views': {
            'default': 'gantt',
            'enabled': ['table', 'gantt'],
            'board': {'group_field': 'stage'},
            'calendar': 'not-a-dict',
        },
    })
    assert config.views is not None
    assert config.views.enabled == ['table']
    assert config.views.default == 'table'
    assert config.views.board.group_field == 'stage'
    assert config.views.calendar is None


def test_parse_views_absent_is_none():
    config = parse_ui_list_view_config({'columns': [{'field': 'status'}]})
    assert config.views is None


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
