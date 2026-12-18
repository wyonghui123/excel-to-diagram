# -*- coding: utf-8 -*-
"""K10a/K10b 通用 UI 读模型契约测试。

覆盖：
1. available_actions 权限/状态判定（Case 领域 provider）
2. available_actions 无权限时禁用
3. related-tasks 抬头 + 子对象任务聚合
4. relations 分区（来源/关联/子对象/挂起）
5. case_action 审批声明（approve_permission / context_object）
6. 增删行/关联动作与 remove_link 服务

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_ui_contracts.py
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meta.core.event_outbox import ensure_outbox_table
from meta.services import case_action_policy as cap
from meta.services import object_relations_service as ors
from meta.services import object_ref_resolver as refr
from meta.services import related_tasks_service as rts
from meta.services import ui_action_availability as uaa
from meta.services.case_service import (
    LINK_RELATIONS,
    CaseError,
    CaseService,
    case_add_line_handler,
    case_add_link_handler,
    case_remove_link_handler,
)
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = ['cases', 'case_lines', 'case_actions', 'case_links', 'case_types',
          'number_sequences', 'holds', 'tasks']

CASE_TYPE_ROW = {
    'tenant_id': 1,
    'code': 'TEST_BASIC',
    'name': '基础案例',
    'domain': 'delivery',
    'source_object_types': '["delivery"]',
    'default_severity': 'minor',
    'stages': '["triage","disposition","execution","verification"]',
    'allowed_action_codes': '["accept","credit_only"]',
    'default_action_by_reason': '{}',
    'liability_mode': 'optional',
    'approval_action_codes': '[]',
    'close_requires_verification': 0,
    'close_evidence_required': 0,
    'status': 'active',
    'sort_order': 100,
}


class _FakeDS:
    """按 SQL 关键字返回固定行的数据源（可用性/选项查询）。"""

    def __init__(self, case_types=None, case_actions=None, case_links=None):
        self._case_types = case_types or []
        self._case_actions = case_actions or []
        self._case_links = case_links or []

    def query(self, sql, params=None):
        if 'case_types' in sql:
            return list(self._case_types)
        if 'case_actions' in sql:
            return list(self._case_actions)
        if 'case_links' in sql:
            return list(self._case_links)
        return []


class _FakeRegistry:
    def __init__(self, metas):
        self._metas = metas

    def get(self, name):
        return self._metas.get(name)

    def all(self):
        return list(self._metas.values())


def _meta(name, actions, table_name=''):
    return SimpleNamespace(
        id=name,
        name=name,
        table_name=table_name,
        display_name_field='id',
        semantics=SimpleNamespace(meaning=name),
        document=None,
        ui_view_config=SimpleNamespace(
            detail=SimpleNamespace(actions=actions)),
    )


@pytest.fixture(autouse=True)
def _clean_providers():
    uaa.clear_availability_providers()
    yield
    uaa.clear_availability_providers()


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def test_available_actions_state_machine():
    """open 状态：可解决，不可关闭/重开；提出处置带动态动作下拉。"""
    cap.register_case_availability()
    meta = _meta('case', [
        {'action': 'case.resolve'},
        {'action': 'case.close'},
        {'action': 'case.reopen'},
        {'action': 'case.propose_action'},
    ])
    ds = _FakeDS(case_types=[dict(CASE_TYPE_ROW)])
    record = {'id': 1, 'status': 'open', 'stage': 'triage',
              'case_type_code': 'TEST_BASIC'}

    result = uaa.describe_available_actions(meta, record, data_source=ds)

    assert result['case.resolve']['enabled'] is True
    assert result['case.close']['enabled'] is False
    assert '关闭' in result['case.close']['reason']
    assert result['case.reopen']['enabled'] is False
    options = result['case.propose_action']['input_fields'][0]['options']
    assert {o['value'] for o in options} == {'accept', 'credit_only'}


def test_available_actions_permission_denied():
    meta = _meta('demo', [{'action': 'demo.do', 'permission': 'demo:do'}])
    checker = lambda code: False  # noqa: E731

    result = uaa.describe_available_actions(
        meta, {'id': 1}, permission_checker=checker)

    assert result['demo.do'] == {'enabled': False, 'reason': '无操作权限'}


def test_related_tasks_aggregates_head_and_child(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn()
    create_tables(ds, TABLES, with_indexes=True)
    ensure_outbox_table(ds)

    insert(ds, 'case_actions', tenant_id=1, case_id=1, action_code='accept',
           action_group='disposition', status='proposed', dedupe_key='K1')
    action_id = ds.query('SELECT id FROM case_actions LIMIT 1')[0]['id']
    insert(ds, 'tasks', id='TASK-HEAD-1', tenant_id=1, code='T-HEAD',
           title='案例任务',
           type='corrective', status='pending', priority='high',
           executor_type='user',
           doc_ref='CASE-001', doc_ref_type='case', doc_ref_id='1')
    insert(ds, 'tasks', id='TASK-CHILD-1', tenant_id=1, code='T-CHILD',
           title='动作审批',
           type='approval', status='approval_pending', priority='normal',
           executor_type='user',
           doc_ref='ACT-001', doc_ref_type='case_action',
           doc_ref_id=str(action_id),
           inputs='{"approve_permission": "case:approve_action"}')
    ds.commit()

    fake = _FakeRegistry({
        'case': _meta('case', [], table_name='cases'),
        'case_action': _meta('case_action', [], table_name='case_actions'),
    })
    old = rts.registry
    rts.registry = fake
    try:
        data = rts.list_related_tasks(
            ds, 'case', 1,
            config={'child_objects': [{'object': 'case_action',
                                       'parent_field': 'case_id'}]})
    finally:
        rts.registry = old

    assert data['total'] == 2
    codes = {item['code'] for item in data['items']}
    assert codes == {'T-HEAD', 'T-CHILD'}
    child = [i for i in data['items'] if i['code'] == 'T-CHILD'][0]
    assert child['approve_permission'] == 'case:approve_action'
    assert child['is_head'] is False


def test_relation_groups_build(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn()
    create_tables(ds, TABLES, with_indexes=True)

    insert(ds, 'case_lines', tenant_id=1, case_id=1, line_no=1,
           source_line_type='delivery_line', source_line_id='7',
           item_id=7, qty_affected=2, batch_key='B1')
    insert(ds, 'case_links', tenant_id=1, case_id=1, relation='other',
           object_type='delivery', object_id=9, direction='out', remark='签收单')
    insert(ds, 'holds', tenant_id=1, object_type='case', record_id=1,
           rule_key='R1', code='QUALITY_HOLD', reason='待处置', applied_at='2026-11-20')
    ds.commit()

    fake = _FakeRegistry({
        'case': _meta('case', [], table_name='cases'),
        'case_line': _meta('case_line', [], table_name='case_lines'),
        'case_link': _meta('case_link', [], table_name='case_links'),
        'delivery': _meta('delivery', [], table_name='deliveries'),
    })
    old_ref, old_ors = refr.registry, ors.registry
    refr.registry = fake
    ors.registry = fake
    try:
        groups = ors.build_relation_groups(
            ds, 'case',
            {'id': 1, 'source_object_type': 'delivery',
             'source_object_id': 9, 'source_doc_no': 'DN-001'},
            config={
                'source': {'object_type_field': 'source_object_type',
                           'object_id_field': 'source_object_id',
                           'doc_no_field': 'source_doc_no'},
                'links': {'object': 'case_link', 'foreign_key': 'case_id'},
                'children': [{'object': 'case_line', 'parent_field': 'case_id'}],
                'holds': {'object_types': ['case', 'case_line']},
            })
    finally:
        refr.registry, ors.registry = old_ref, old_ors

    keys = {group['key'] for group in groups}
    assert {'source', 'links', 'children:case_line', 'holds'} <= keys
    links = [g for g in groups if g['key'] == 'links'][0]
    assert links['items'][0]['relation'] == 'other'
    assert links['items'][0]['ref']['object_type'] == 'delivery'


def test_case_action_approval_declaration():
    from meta.core import approval_meta_loader

    approval_meta_loader.reload()
    meta = approval_meta_loader.get_approval_meta('case_action')

    assert meta.get('approve_permission') == 'case:approve_action'
    assert meta.get('context_object', {}).get('object_type') == 'case_action'


def test_add_line_add_link_remove_link(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn()
    create_tables(ds, TABLES, with_indexes=True)
    ensure_outbox_table(ds)
    insert(ds, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
           pattern='CASE-{SEQ:4}', start_value=1, on_exhaust='error', status='active')
    insert(ds, 'case_types', **CASE_TYPE_ROW)
    ds.commit()

    service = CaseService(ds)
    case = service.open_case({'title': 'UI 契约', 'case_type_code': 'TEST_BASIC',
                              'source_object_type': 'delivery',
                              'source_object_id': '9'})
    case_id = case['id']

    service.add_line(case_id, {'source_line_type': 'delivery_line',
                               'source_line_id': '7', 'item_id': 7,
                               'qty_affected': 2, 'batch_key': 'B1'},
                     actor='tester')
    service.add_link(case_id, {'relation': 'other', 'object_type': 'delivery',
                               'object_id': 9}, actor='tester')
    link_id = ds.query('SELECT id FROM case_links LIMIT 1')[0]['id']

    service.remove_link(case_id, link_id, actor='tester')
    assert ds.query('SELECT id FROM case_links') == []

    with pytest.raises(CaseError):
        service.remove_link(case_id, link_id)

    # 动作 handler 已导出（注册在 register_all_bo_actions 中统一完成）
    assert callable(case_add_line_handler)
    assert callable(case_add_link_handler)
    assert callable(case_remove_link_handler)


def test_verify_effectiveness_state_rules():
    """验证有效性仅 resolved 可用；provider 必须按对象 id 命中（name 是显示名）。"""
    cap.register_case_availability()
    meta = _meta('case', [{'action': 'case.verify_effectiveness'}])
    meta.name = '案例'  # 模拟真实元数据：name 为中文显示名
    ds = _FakeDS(case_types=[dict(CASE_TYPE_ROW)])

    open_entry = uaa.describe_available_actions(
        meta, {'id': 1, 'status': 'open', 'case_type_code': 'TEST_BASIC'},
        data_source=ds)['case.verify_effectiveness']
    assert open_entry['enabled'] is False

    resolved_entry = uaa.describe_available_actions(
        meta, {'id': 1, 'status': 'resolved', 'case_type_code': 'TEST_BASIC'},
        data_source=ds)['case.verify_effectiveness']
    assert resolved_entry['enabled'] is True
    fields = {f['field']: f for f in resolved_entry['input_fields']}
    assert fields['effective']['required'] is True
    assert {o['value'] for o in fields['effective']['options']} == {True, False}


def test_case_yaml_declares_ui_contract():
    """真实 YAML 声明完整：动作条 / 任务分区 / 关联分区 / 行动作（防配置回退）。"""
    import os

    import yaml

    schemas = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
        'schemas')
    with open(os.path.join(schemas, 'case.yaml'), encoding='utf-8') as fh:
        case_data = yaml.safe_load(fh)
    detail = case_data['ui_view_config']['detail']

    action_ids = {a.get('action') for a in detail.get('actions', [])
                  if isinstance(a, dict)}
    assert {'case.change_stage', 'case.propose_action', 'case.resolve',
            'case.verify_effectiveness', 'case.close', 'case.reopen',
            'case.cancel', 'case.add_line', 'case.add_link',
            'case.remove_link'} <= action_ids

    tabs = {t.get('id'): t for t in detail.get('tabs', [])}
    assert tabs['tasks']['tasks_config'].get('child_objects')
    relation = tabs['relations']['relation_config']
    assert relation['links']['object'] == 'case_link'
    assert set(relation['links']['relation_labels']) == set(LINK_RELATIONS)
    # 分区顺序：概览/来源/受影响/处置/任务/关联/时限
    orders = {tab_id: tab.get('order') for tab_id, tab in tabs.items()}
    assert orders['basic'] == 10 and orders['source'] == 20
    assert orders['tasks'] == 50 and orders['relations'] == 60
    assert orders['closure'] == 70
    child_orders = {c.get('child_object'): c.get('order')
                    for c in case_data['ui_view_config'].get('child_sections', [])}
    assert child_orders['case_line'] == 30 and child_orders['case_action'] == 40

    with open(os.path.join(schemas, 'case_action.yaml'), encoding='utf-8') as fh:
        action_data = yaml.safe_load(fh)
    action_ids = {a.get('action')
                  for a in action_data['ui_view_config']['detail'].get('actions', [])
                  if isinstance(a, dict)}
    assert {'case.approve_action', 'case.reject_action',
            'case.cancel_action'} <= action_ids
