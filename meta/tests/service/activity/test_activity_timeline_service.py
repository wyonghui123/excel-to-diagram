# -*- coding: utf-8 -*-
"""CAP-27 活动时间线三源合并（§4.5）：审计 + 任务事件 + 人工留言/活动。

测试入口（唯一）::

    python d:\\filework\\test.py --file "meta/tests/service/test_activity_timeline_service.py"
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


from meta.core.task_event_schema import ensure_task_event_tables
from meta.migrations.v410__activity_log import ACTIVITY_LOG_DDL
from meta.services.activity_timeline_service import DEFAULT_SOURCES, list_activities
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit


def _stub_meta(sources=None):
    """最小元对象桩；sources=None 表示对象未声明 activity_timeline。"""
    tabs = []
    if sources is not None:
        tabs.append(SimpleNamespace(
            type='activity_timeline', props={'sources': sources}))
    return SimpleNamespace(
        id='sales_order',
        ui_view_config=SimpleNamespace(
            detail=SimpleNamespace(tabs=tabs, facets=[]),
            list=SimpleNamespace(markers={})))


def _stub_meta_facets(sources):
    """销售订单形态：无 tabs，只在 facets 声明 activity_timeline。"""
    return SimpleNamespace(
        id='sales_order',
        ui_view_config=SimpleNamespace(
            detail=SimpleNamespace(tabs=[], facets=[SimpleNamespace(
                type='activity_timeline', props={'sources': sources})]),
            list=SimpleNamespace(markers={})))


@pytest.fixture()
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    create_tables(data_source, ['audit_logs', 'tasks'], with_indexes=True)
    ensure_task_event_tables(data_source)
    for statement in ACTIVITY_LOG_DDL:
        data_source.execute(statement)
    data_source.commit()
    yield data_source
    data_source.disconnect()


def _seed_three_sources(ds):
    insert(
        ds, 'audit_logs', object_type='sales_order', object_id=7,
        action='open_case', field_name='status', old_value='draft',
        new_value='open', user_name='alice',
        created_at='2026-11-19 09:00:00')
    insert(
        ds, 'tasks', id='TASK-1', title='整改任务', type='remediation',
        status='done', executor_type='human', doc_ref_type='sales_order',
        doc_ref_id='7', created_at='2026-11-19 10:00:00')
    insert(
        ds, 'task_events', id='EVT-1', task_id='TASK-1', event_type='completed',
        from_status='ready', to_status='done', actor='bob', reason='完成',
        occurred_at='2026-11-19 10:30:00')
    insert(
        ds, 'activity_log', object_type='sales_order', object_id=7,
        kind='note', visibility='internal', body='请复核', author_id='carol',
        status='open', tenant_id=1, created_at='2026-11-19 11:00:00')
    insert(
        ds, 'activity_log', object_type='sales_order', object_id=7,
        kind='activity', visibility='internal', subject='补材料',
        author_id='carol', assignee_id='dave', status='done',
        done_at='2026-11-19 13:00:00', tenant_id=1,
        created_at='2026-11-19 12:00:00')
    ds.commit()


def test_three_sources_merged_and_sorted(ds):
    _seed_three_sources(ds)
    result = list_activities(
        ds, _stub_meta(['audit_logs', 'task_events', 'activity_log']), {'id': 7})

    assert [item['at'] for item in result['items']] == [
        '2026-11-19 13:00:00',
        '2026-11-19 12:00:00',
        '2026-11-19 11:00:00',
        '2026-11-19 10:30:00',
        '2026-11-19 09:00:00',
    ]
    assert [item['source'] for item in result['items']] == [
        'log', 'log', 'log', 'task', 'audit']
    assert result['total'] == 5


def test_activity_done_item_derived_from_same_row(ds):
    _seed_three_sources(ds)
    items = list_activities(
        ds, _stub_meta(['audit_logs', 'task_events', 'activity_log']),
        {'id': 7})['items']
    log_items = [item for item in items if item['source'] == 'log']
    activity_id = next(
        int(item['key'].split(':')[1]) for item in log_items
        if item.get('key', '').endswith(':create'))

    create = next(i for i in log_items
                  if i.get('key') == 'activity_log:%d:create' % activity_id)
    done = next(i for i in log_items
                if i.get('key') == 'activity_log:%d:done' % activity_id)
    assert create['status'] == 'open'
    assert create['title'] == '补材料'
    assert done['status'] == 'done'
    assert done['at'] == '2026-11-19 13:00:00'
    # 同一行派生：库里仍然只有 2 条 activity_log（1 note + 1 activity）
    rows = ds.query('SELECT COUNT(*) AS n FROM activity_log')
    assert rows[0]['n'] == 2


def test_undeclared_activity_log_source_unchanged(ds):
    assert DEFAULT_SOURCES == ('audit_logs', 'task_events')
    _seed_three_sources(ds)

    result = list_activities(
        ds, _stub_meta(['audit_logs', 'task_events']), {'id': 7})
    assert all(item['source'] != 'log' for item in result['items'])
    assert result['total'] == 2

    # 无 activity_timeline 声明时回落到默认两源，行为完全不变
    fallback = list_activities(ds, _stub_meta(), {'id': 7})
    assert fallback['total'] == 2
    assert all(item['source'] != 'log' for item in fallback['items'])


def test_facets_declaration_enables_activity_log(ds):
    """销售订单无 tabs，仅 facets 声明 sources 也要合并人工留言/活动。"""
    _seed_three_sources(ds)

    result = list_activities(
        ds, _stub_meta_facets(['audit_logs', 'task_events', 'activity_log']),
        {'id': 7})

    assert result['total'] == 5
    assert any(item['source'] == 'log' for item in result['items'])