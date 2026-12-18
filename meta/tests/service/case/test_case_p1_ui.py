# -*- coding: utf-8 -*-
"""K10e P1 UI 读模型测试（E2 反向相关案例 / E3 阶段与活动 / E4 列表标记）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_p1_ui.py
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meta.core.models import registry
from meta.core.task_event_schema import ensure_task_event_tables
from meta.services.activity_timeline_service import list_activities
from meta.services.row_markers_service import attach_markers
from meta.services.object_relations_service import build_relation_groups
from meta.services.stage_indicator_service import describe_stages
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = ['cases', 'case_types', 'holds', 'tasks', 'audit_logs']


def _stub_meta(object_id='case', table_name='', tabs=None, markers=None):
    """最小元对象桩：只暴露读模型实际访问的属性。"""
    return SimpleNamespace(
        id=object_id,
        table_name=table_name,
        ui_view_config=SimpleNamespace(
            detail=SimpleNamespace(tabs=tabs or []),
            list=SimpleNamespace(markers=markers or {}),
        ),
    )


def _prepare_case_p1_ui_schema(source):
    """建表（module 级只执行一次，用例复制模板库）。"""
    create_tables(source, TABLES, with_indexes=True)
    ensure_task_event_tables(source)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_p1_ui_tpl', _prepare_case_p1_ui_schema,
        filename='case_p1_ui.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_p1_ui.db')
    original = registry.get('case')
    registry.register(_stub_meta('case', 'cases'))
    try:
        yield {'ds': ds}
    finally:
        if original is not None:
            registry.register(original)
        else:
            registry.unregister('case')


def _seed_case(ds, case_no, *, status='open', due_at='2099-01-01 00:00:00',
               source_type='delivery', source_id='D-1',
               case_type_code='TEST_TYPE'):
    insert(
        ds, 'cases', case_no=case_no, case_type_id=1,
        case_type_code=case_type_code, source_object_type=source_type,
        source_object_id=source_id, title='K10e 案例', severity='minor',
        status=status, stage='triage', detected_at='2026-11-01 00:00:00',
        opened_at='2026-11-01 00:00:00', opened_by='tester', due_at=due_at)
    ds.commit()


# ── E2 来源对象反向「相关案例」 ──────────────────────────────────────

_RELATED_CONFIG = {
    'related_cases': {
        'object': 'case',
        'source_type_field': 'source_object_type',
        'source_id_field': 'source_object_id',
        'label': '相关案例',
        'limit': 20,
    },
}


def test_related_cases_reverse_lookup(env):
    ds = env['ds']
    _seed_case(ds, 'CASE-001', status='open', due_at='2020-01-01 00:00:00')
    _seed_case(ds, 'CASE-002', status='resolved', due_at='2020-01-01 00:00:00')
    _seed_case(ds, 'CASE-003', source_id='D-OTHER')

    groups = build_relation_groups(ds, 'delivery', {'id': 'D-1'}, _RELATED_CONFIG)

    assert len(groups) == 1
    group = groups[0]
    assert group['key'] == 'related_cases'
    assert group['kind'] == 'related_cases'
    assert group['label'] == '相关案例'
    assert len(group['items']) == 2

    items = {item['ref']['display_name']: item for item in group['items']}
    assert items['CASE-001']['overdue'] is True
    assert items['CASE-002']['overdue'] is False  # resolved 属终态
    assert items['CASE-001']['direction'] == 'in'
    assert items['CASE-001']['ref']['object_type'] == 'case'
    assert items['CASE-001']['ref']['exists'] is True


def test_related_cases_empty_group_not_returned(env):
    ds = env['ds']
    groups = build_relation_groups(
        ds, 'delivery', {'id': 'D-NONE'}, {'related_cases': {'object': 'case'}})
    assert groups == []


# ── E3 阶段步进 / 活动时间线 ─────────────────────────────────────────

_STAGE_TABS = [SimpleNamespace(type='stage_indicator', props={
    'stages_source': 'case_types.stages',
    'current_field': 'stage',
    'type_field': 'case_type_code',
})]


def test_describe_stages_resolves_current(env):
    ds = env['ds']
    insert(
        ds, 'case_types', tenant_id=1, code='TEST_TYPE', name='测试类型',
        domain='delivery', source_object_types='["delivery"]',
        default_severity='minor',
        stages='["triage","disposition","execution","verification"]',
        allowed_action_codes='[]', status='active', sort_order=100)
    ds.commit()

    info = describe_stages(
        ds, _stub_meta(tabs=_STAGE_TABS),
        {'id': 1, 'case_type_code': 'TEST_TYPE', 'stage': 'disposition'})

    assert info is not None
    assert info['current'] == 'disposition'
    assert info['current_index'] == 1
    assert info['total'] == 4
    assert [s['value'] for s in info['stages']] == [
        'triage', 'disposition', 'execution', 'verification']


def test_describe_stages_undeclared_returns_none(env):
    ds = env['ds']
    assert describe_stages(ds, _stub_meta(), {'id': 1, 'stage': 'triage'}) is None


_TIMELINE_TABS = [SimpleNamespace(type='activity_timeline', props={
    'sources': ['audit_logs', 'task_events'],
})]


def test_list_activities_merges_and_sorts(env):
    ds = env['ds']
    insert(
        ds, 'audit_logs', object_type='case', object_id=7, action='open_case',
        field_name='status', old_value='draft', new_value='open',
        user_name='alice', created_at='2026-11-19 09:00:00')
    insert(
        ds, 'tasks', id='TASK-1', title='整改任务', type='remediation',
        status='done', executor_type='human', doc_ref_type='case',
        doc_ref_id='7', created_at='2026-11-19 10:00:00')
    insert(
        ds, 'task_events', id='TE-1', task_id='TASK-1', event_type='completed',
        from_status='ready', to_status='done', actor='bob',
        reason='完成', occurred_at='2026-11-19 11:00:00')
    ds.commit()

    result = list_activities(ds, _stub_meta(tabs=_TIMELINE_TABS), {'id': 7})

    assert result['total'] == 2
    assert [item['source'] for item in result['items']] == ['task', 'audit']
    latest = result['items'][0]
    assert latest['at'] == '2026-11-19 11:00:00'
    assert latest['actor'] == 'bob'
    assert latest['status'] == 'done'
    assert latest['detail'] == 'ready → done'


def test_list_activities_undeclared_returns_empty(env):
    ds = env['ds']
    assert list_activities(ds, _stub_meta(), {'id': 7}) == {
        'items': [], 'total': 0}


# ── E4 列表行标记（超期 / 挂起） ────────────────────────────────────

_MARKERS = {
    'overdue': {
        'field': 'due_at',
        'status_field': 'status',
        'terminal': ['resolved', 'closed', 'cancelled'],
    },
    'held': {'object_types': ['case']},
}


def test_attach_markers_overdue_and_held(env):
    ds = env['ds']
    insert(
        ds, 'holds', object_type='case', record_id=1, rule_key='R1',
        code='BLOCK', reason='待处理', applied_by='system',
        applied_at='2026-11-19 08:00:00')
    ds.commit()

    rows = [
        {'id': 1, 'due_at': '2020-01-01 00:00:00', 'status': 'open'},
        {'id': 2, 'due_at': '2099-01-01 00:00:00', 'status': 'open'},
        {'id': 3, 'due_at': '2020-01-01 00:00:00', 'status': 'resolved'},
    ]
    attach_markers(ds, 'case', rows, _stub_meta(markers=_MARKERS))

    assert rows[0]['_markers'] == {'overdue': True, 'held': True}
    assert rows[1]['_markers'] == {'overdue': False, 'held': False}
    assert rows[2]['_markers'] == {'overdue': False, 'held': False}


def test_attach_markers_undeclared_noop(env):
    ds = env['ds']
    rows = [{'id': 1, 'due_at': '2020-01-01 00:00:00', 'status': 'open'}]
    attach_markers(ds, 'case', rows, _stub_meta())
    assert '_markers' not in rows[0]
