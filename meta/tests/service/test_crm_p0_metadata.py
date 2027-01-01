# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 元数据契约回归：枚举 / 状态机 / 索引 / 外键 / 菜单 / UI。

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-01..P0-12、§10 ⑦⑩

运行: python d:\\filework\\test.py --file meta/tests/service/test_crm_p0_metadata.py
"""
# ALLOW_SQLITE_SYNTAX: CONTACT_DDL / PRAGMA 经兼容连接（new_compat_conn）翻译到 PG，双后端已验证。
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.menu_layering import group_for
from meta.migrations.v698__crm_enums import ENUMS, SEQUENCES
from meta.migrations.v699__contacts import CONTACT_DDL

pytestmark = pytest.mark.unit

_META_DIR = Path(__file__).resolve().parents[2]
_SCHEMA_DIR = _META_DIR / 'schemas'
_SERVICE_DIR = _META_DIR / 'services'

_CRM_YAMLS = ('contact', 'crm_lead', 'crm_opportunity',
              'crm_opportunity_line', 'activity')


def _load(name):
    with open(_SCHEMA_DIR / ('%s.yaml' % name), 'rb') as fh:
        return yaml.safe_load(fh) or {}


def _snapshot():
    return (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')


def _fields(schema):
    return {f['id']: f for f in (schema.get('fields') or []) if f.get('id')}


def _is_association(field):
    ui = field.get('ui') or {}
    if ui.get('widget') == 'association' or ui.get('relation'):
        return True
    display = (field.get('semantics') or {}).get('display') or {}
    if display.get('type') == 'association':
        return True
    source = (field.get('value_help') or {}).get('source') or {}
    if source.get('target_bo'):
        return True
    return field.get('type') == 'reference'


# ---------------------------------------------------------------- P0-01 枚举

def test_p0_01_enum_seeds():
    values = {enum_id: {v[0] for v in items} for enum_id, _n, _d, items in ENUMS}
    assert {'web', 'phone', 'referral', 'exhibition', 'partner',
            'advertisement', 'other'} <= values['crm_lead_source']
    assert {'qualify', 'develop', 'propose', 'negotiate', 'close'} \
        <= values['crm_opportunity_stage']
    assert {'visit', 'call', 'email', 'meeting', 'wechat', 'other'} \
        <= values['activity_type']
    assert {'economic', 'technical', 'user', 'coach'} \
        <= values['crm_decision_role']
    assert {'CRM_LEAD_NO', 'CRM_OPP_NO', 'CONTACT_NO', 'ACTIVITY_NO'} \
        <= {s[0] for s in SEQUENCES}


# -------------------------------------------------- P0-03/04/06 状态机规模

def test_p0_03_lead_state_machine():
    schema = _load('crm_lead')
    assert [s['code'] for s in schema['states']] == [
        'new', 'assigned', 'following', 'qualified',
        'converted', 'disqualified', 'recycled']
    assert len(schema['transitions']) == 7


def test_s10_03_converted_lead_is_readonly():
    """§10 ③：转化后线索只读（事实字段不可再编辑）。"""
    policies = {p['id']: p for p in _load('crm_lead').get('field_policies') or []}
    policy = policies['crm_lead_converted_readonly']
    assert policy['when'] == {'state': ['converted']}
    assert policy['effect'] == 'readonly'
    assert 'name' in policy['fields']


def test_p0_04_opportunity_status_and_stage():
    schema = _load('crm_opportunity')
    assert [s['code'] for s in schema['states']] == [
        'open', 'suspended', 'won', 'lost']
    assert len(schema['transitions']) == 5
    # stage 是普通字段（5 值），不是状态机
    stage = _fields(schema)['stage']
    assert stage.get('type') in ('enum', 'string')
    assert stage.get('db_column') == 'stage'
    for column in ('owner_user_id', 'org_id', 'sales_org_id'):
        assert column in _fields(schema)


def test_p0_06_activity_state_machine():
    schema = _load('activity')
    assert [s['code'] for s in schema['states']] == [
        'planned', 'in_progress', 'completed', 'cancelled']
    assert len(schema['transitions']) == 5
    for ref in ('lead_id', 'opportunity_id', 'contact_id',
                'account_id', 'case_id'):
        assert ref in _fields(schema)
    policies = {p['id']: p for p in schema.get('field_policies') or []}
    assert policies['activity_completed_readonly']['when'] == {
        'state': ['completed']}
    assert policies['activity_completed_readonly']['effect'] == 'readonly'


# ------------------------------------------- P0-02 联系人唯一索引与联系方式

def test_p0_02_contact_unique_index_and_columns():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('crm_contacts.db')
    try:
        for statement in CONTACT_DDL:
            conn.execute(statement)
        columns = {row[1] for row in conn.execute('PRAGMA table_info(contacts)')}
        assert {'mobile', 'email'} <= columns

        indexes = {row[1] for row in conn.execute('PRAGMA index_list(contacts)')}
        assert 'ux_contacts_relation_party' in indexes
        indexed = [row[2] for row in conn.execute(
            "PRAGMA index_info('ux_contacts_relation_party')")]
        assert indexed == ['tenant_id', 'party_relation_id', 'party_id']

        insert = ('INSERT INTO contacts (contact_no, party_relation_id, '
                  'party_id, name) VALUES (?, ?, ?, ?)')
        conn.execute(insert, ('CON-1', 10, 100, '张三'))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, ('CON-2', 10, 100, '张三-重复'))
    finally:
        conn.close()


# ------------------------------------------------------- P0-05 商机行关系

def test_p0_05_opportunity_line_foreign_key():
    schema = _load('crm_opportunity_line')
    assert 'item_name_text' in _fields(schema)
    assert ('crm_opportunity_line_to_opportunity'
            in {r['id'] for r in schema.get('relations') or []})
    assert ('FOREIGN KEY (opportunity_id) REFERENCES crm_opportunities(id)'
            in _snapshot())


# ----------------------------------------------------- P0-06 活动引用外键

def test_p0_06_activity_reference_foreign_keys():
    snapshot = _snapshot()
    pairs = {
        'lead_id': 'crm_leads',
        'opportunity_id': 'crm_opportunities',
        'contact_id': 'contacts',
        'account_id': 'customer_accounts',
        'case_id': 'cases',
    }
    for column, target in pairs.items():
        assert ('FOREIGN KEY (%s) REFERENCES %s' % (column, target)) \
            in snapshot, 'activities.%s 缺 FK → %s' % (column, target)


# ------------------------------------------------------ P0-07 菜单分组

def test_p0_07_menu_group_mapping():
    assert group_for('crm_lead-list', 'crm_lead') == 'crm'
    assert group_for('crm_opportunity-list', 'crm_opportunity') == 'crm'
    assert group_for('crm_opportunity_line-list',
                     'crm_opportunity_line') == 'crm'
    assert group_for('contact-list', 'contact') == 'party-master'
    assert group_for('activity-list', 'activity') == 'project-task-center'


# ------------------------------------------------------ P0-12 UI 三态与细节

def test_p0_12_ui_view_config_has_three_states():
    for name in _CRM_YAMLS:
        config = _load(name).get('ui_view_config') or {}
        for state in ('list', 'form', 'detail'):
            assert config.get(state), '%s 缺 ui_view_config.%s' % (name, state)


def test_p0_12_opportunity_detail_lines_and_timeline():
    detail = _load('crm_opportunity')['ui_view_config']['detail']
    tabs = {tab['id']: tab for tab in detail.get('tabs') or []}
    child = [t for t in tabs.values() if t.get('type') == 'child_list']
    assert any(t.get('child_object') == 'crm_opportunity_line'
               for t in child)
    assert any(t.get('type') == 'activity_timeline' for t in tabs.values())


def test_p0_12_lead_detail_convert_action():
    detail = _load('crm_lead')['ui_view_config']['detail']
    actions = {a['id']: a for a in detail.get('actions') or []}
    assert actions['convert']['action'] == 'crm_lead.convert'
    assert actions['convert']['permission'] == 'crm_lead:convert'


def test_p0_12_activity_detail_state_actions():
    schema = _load('activity')
    detail = schema['ui_view_config']['detail']
    action_names = {a.get('action') for a in detail.get('actions') or []}
    expected = {'activity.%s' % t['action'] for t in schema['transitions']}
    assert expected <= action_names


# --------------------------------------- §10 ⑦ 列表 / 详情无裸 ID

def test_deletion_guard_declares_reverse_references():
    """上下游删除保护：restrict_on 必须是 dict 规则（字符串会被静默丢弃）。"""
    def _rules(name):
        policy = _load(name).get('deletion_policy') or {}
        return {(r.get('table'), r.get('foreign_key'))
                for r in policy.get('restrict_on') or []
                if isinstance(r, dict)}

    assert ('crm_opportunity_lines', 'opportunity_id') in _rules('crm_opportunity')
    assert ('activities', 'opportunity_id') in _rules('crm_opportunity')
    assert ('sales_quotations', 'opportunity_id') in _rules('crm_opportunity')
    assert ('crm_opportunities', 'source_lead_id') in _rules('crm_lead')
    assert ('activities', 'lead_id') in _rules('crm_lead')
    assert ('crm_opportunities', 'primary_contact_id') in _rules('contact')
    assert ('activities', 'contact_id') in _rules('contact')

    activity = _load('activity')
    assert (activity.get('deletability') or {}).get('condition') == 'false'
    permissions = (activity.get('authorization') or {}).get('permissions') or {}
    assert 'delete' not in permissions


def test_s10_07_no_bare_id_in_ui():
    for name in _CRM_YAMLS:
        schema = _load(name)
        fields = _fields(schema)
        config = schema.get('ui_view_config') or {}

        for column in (config.get('list') or {}).get('columns') or []:
            field_id = column.get('field')
            if not field_id or not field_id.endswith('_id') or field_id == 'id':
                continue
            assert column.get('render_as') == 'association', \
                '%s 列表裸 ID: %s' % (name, field_id)
            assert column.get('display_field') or column.get('target_type'), \
                '%s 列表关联缺显示字段: %s' % (name, field_id)

        for tab in (config.get('detail') or {}).get('tabs') or []:
            for field_id in tab.get('fields') or []:
                if not field_id.endswith('_id') or field_id == 'id':
                    continue
                field = fields.get(field_id)
                assert field is not None, '%s 详情引用未声明字段: %s' % (
                    name, field_id)
                assert _is_association(field), '%s 详情裸 ID: %s' % (
                    name, field_id)


# --------------------------------------- §10 ⑩ 不双写 activity_log

def test_s10_10_crm_services_do_not_touch_activity_log():
    targets = ('crm_lead_service.py', 'crm_opportunity_service.py',
               'activity_service.py', 'contact_service.py',
               'crm_guard_interceptors.py')
    for filename in targets:
        source = (_SERVICE_DIR / filename).read_text(encoding='utf-8')
        assert 'activity_log' not in source, \
            '%s 不应直接读写 activity_log' % filename