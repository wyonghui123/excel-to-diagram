# -*- coding: utf-8 -*-
"""[B6-T10 2026-12-15] 服务台 UI 契约测试（T6/T7/T8/T9）。

覆盖：
  · 通用页面与入口：无 HR 专用页面文件/路由，入口来自 ui_view_config.menu 预设；
  · case 工作台：消息 tab / 回复动作 / 内部备注动作由 YAML 声明；
  · kb_article：反馈 tab / 过期标记 / 生命周期动作可用性；
  · 自助帮助中心：/self/help 页面与 API 客户端存在且不写死 HR；
  · MenuAutoGenerator 从 YAML 预设生成菜单（不手写菜单 SQL）。
"""
import os

import pytest
import yaml
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO = os.path.dirname(ROOT)


def _load_yaml(name):
    path = os.path.join(ROOT, 'schemas', name)
    with open(path, 'r', encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def _read(rel):
    with open(os.path.join(REPO, rel), 'r', encoding='utf-8') as handle:
        return handle.read()


def test_case_detail_declares_messages_tab_and_reply_actions():
    case = _load_yaml('case.yaml')
    detail = case['ui_view_config']['detail']
    tabs = {tab.get('id'): tab for tab in detail.get('tabs', [])}
    assert 'messages' in tabs
    assert tabs['messages'].get('type') == 'case_messages'

    action_ids = {item.get('action') for item in detail.get('actions', [])}
    assert 'case.post_message' in action_ids
    assert 'case.add_internal_note' in action_ids

    runtime_refs = {item.get('action_ref') for item in case.get('action_runtime', [])}
    assert 'case.post_message' in runtime_refs
    assert 'case.add_internal_note' in runtime_refs


def test_kb_article_declares_feedback_tab_expired_marker_and_actions():
    kb = _load_yaml('kb_article.yaml')
    ui = kb['ui_view_config']
    tabs = {tab.get('id'): tab for tab in ui['detail'].get('tabs', [])}
    assert 'feedback' in tabs
    assert tabs['feedback'].get('type') == 'kb_feedback'
    assert 'expired' in ui['list'].get('markers', {})
    row_actions = {item.get('action') for item in ui['list'].get('actions', [])}
    assert {'kb_article.publish', 'kb_article.archive'} <= row_actions


def test_hr_entries_are_menu_presets_not_dedicated_pages():
    case = _load_yaml('case.yaml')
    kb = _load_yaml('kb_article.yaml')
    case_presets = case['ui_view_config']['menu'].get('presets', [])
    kb_presets = kb['ui_view_config']['menu'].get('presets', [])
    assert any(p.get('code') == 'hr-helpdesk' for p in case_presets)
    assert any(p.get('code') == 'hr-knowledge' for p in kb_presets)
    hr_preset = next(p for p in case_presets if p.get('code') == 'hr-helpdesk')
    assert hr_preset.get('filters', {}).get('case_type_code__in')

    views_dir = os.path.join(REPO, 'src', 'views')
    bad = []
    for dirpath, _, filenames in os.walk(views_dir):
        for name in filenames:
            lower = name.lower()
            if 'helpdesk' in lower or 'hr-help' in lower:
                bad.append(os.path.join(dirpath, name))
    assert bad == []


def test_menu_auto_generator_builds_preset_menus_from_yaml():
    from meta.core.models import registry
    from meta.services.menu_auto_generator import MenuAutoGenerator

    generator = MenuAutoGenerator()
    case_obj = registry.get('case')
    assert case_obj is not None
    menus = generator.generate_preset_menus(case_obj)
    hr_menu = next((m for m in menus if m.get('menu_code') == 'hr-helpdesk'), None)
    assert hr_menu is not None
    assert hr_menu.get('page_type') == 'object_list'
    assert hr_menu.get('primary_object_type') == 'case'
    filters = hr_menu.get('page_config', {}).get('initial_filters') or {}
    assert filters.get('case_type_code__in')

    kb_obj = registry.get('kb_article')
    assert kb_obj is not None
    kb_menus = generator.generate_preset_menus(kb_obj)
    assert any(m.get('menu_code') == 'hr-knowledge' for m in kb_menus)

    all_codes = {m.get('menu_code') for m in generator.generate_all()}
    assert {'hr-helpdesk', 'hr-knowledge'} <= all_codes


def test_frontend_generic_pages_wire_message_and_feedback_panels():
    content = _read('src/components/business/DetailPage/DetailPageContent.vue')
    assert 'CaseMessageTimeline' in content
    assert 'ArticleFeedbackPanel' in content
    sections = _read('src/components/business/DetailPage/detailSections.js')
    assert 'case_messages' in sections
    assert 'kb_feedback' in sections
    generic_list = _read('src/components/business/object/GenericObjectList.vue')
    assert 'initial-filters' in generic_list
    assert 'pageConfig' in generic_list


def test_self_help_routes_and_views_are_config_driven():
    router = _read('src/router/modules/selfService.js')
    assert "path: '/self/help'" in router
    assert "path: '/self/help/cases'" in router
    assert '/self/help/cases/:id' in router

    api = _read('src/utils/api.js')
    assert 'selfHelpApi' in api
    for endpoint in ('/self/help/types', '/self/help/articles', '/self/help/cases'):
        assert endpoint in api

    help_view = _read('src/views/self/HelpCenterView.vue')
    assert 'selfHelpApi.getTypes' in help_view
    # 前端不写死 HR 域/类型码/分类列表
    assert "domain='hr'" not in help_view and 'HR_' not in help_view
    detail_view = _read('src/views/self/HelpCaseDetailView.vue')
    assert 'available_actions' in detail_view or 'availableActions' in detail_view


def test_helpdesk_service_list_messages_and_help_types(tmp_path):
    import json

    from meta.core.event_outbox import ensure_outbox_table
    from meta.core.sql_adapters import SQLiteAdapter
    from meta.services.helpdesk import HelpdeskService
    from meta.tests.factories._raw_sql_bridge import insert
    from meta.tests.shared.schema_subset import create_tables

    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / 'ui_contracts.db'))
    ds.execute('PRAGMA foreign_keys = OFF')
    create_tables(ds, [
        'cases', 'case_lines', 'case_actions', 'case_links', 'case_messages',
        'case_types', 'number_sequences', 'holds', 'enum_types', 'enum_values',
        'audit_logs',
    ], with_indexes=True)
    ensure_outbox_table(ds)
    cursor = insert(
        ds, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}', date_field='detected_date',
        start_value=1, on_exhaust='error', status='active')
    seq_id = cursor.lastrowid
    enum_id = 'HR_REASON_UI'
    insert(ds, 'enum_types', id=enum_id, name='HR原因',
           category='business', mutability='extensible')
    insert(ds, 'enum_values', enum_type_id=enum_id, code='POLICY',
           name='政策咨询', sort_order=1, is_active=1)
    config = {'first_response_hours': 8, 'close_after_days': 7,
              'reopen_days': 7, 'allowed_actions': []}
    insert(ds, 'case_types', tenant_id=1, code='HR_UI_TYPE', name='HR UI 类型',
           domain='hr', source_object_types='["employee","manual"]',
           default_severity='minor',
           stages=json.dumps(['triage', 'assigned', 'in_progress',
                              'waiting_employee', 'resolved']),
           allowed_action_codes='[]',
           default_action_by_reason='{}', liability_mode='none',
           liability_party_types='[]', approval_action_codes='[]',
           approval_rules='[]', due_days=5, action_due_days=2,
           verification_days=7, close_requires_verification=0,
           allow_close_with_open_order=0, close_evidence_required=0,
           is_close_code_required=0, number_sequence_id=seq_id,
           reason_enum_type_id=enum_id, config=json.dumps(config),
           status='active', sort_order=1, description='desc')
    ds.commit()

    service = HelpdeskService(ds)
    types = service.list_help_types()
    assert len(types) == 1
    assert types[0]['code'] == 'HR_UI_TYPE'
    assert types[0]['kb_category'] == ''
    assert types[0]['reasons'] == [{'value': 'POLICY', 'label': '政策咨询'}]

    opened = service.open_ticket(
        {'case_type_code': 'HR_UI_TYPE', 'title': '测试工单'},
        actor='emp1')
    case_id = opened.get('id') or opened.get('case', {}).get('id')
    service.post_message(case_id, '代理回复', visibility='PUBLIC',
                         actor='agent1', author_name='客服A')
    service.add_internal_note(case_id, '内部备注', actor='agent1',
                              author_name='客服A')

    public_only = service.list_messages(case_id, include_internal=False)
    assert all(m['visibility'] == 'PUBLIC' for m in public_only)
    assert any(m['body'] == '代理回复' for m in public_only)
    all_messages = service.list_messages(case_id, include_internal=True)
    assert any(m['visibility'] == 'INTERNAL' for m in all_messages)


def test_kb_article_availability_provider_follows_lifecycle():
    from meta.services.kb_article_service import kb_article_availability

    assert kb_article_availability({'status': 'draft'}, 'kb_article.submit_review', {}, None)['enabled'] is True
    assert kb_article_availability({'status': 'published'}, 'kb_article.submit_review', {}, None)['enabled'] is False
    assert kb_article_availability({'status': 'in_review'}, 'kb_article.publish', {}, None)['enabled'] is True
    assert kb_article_availability({'status': 'draft'}, 'kb_article.publish', {}, None)['enabled'] is False
    assert kb_article_availability({'status': 'published'}, 'kb_article.archive', {}, None)['enabled'] is True
    assert kb_article_availability({'status': 'draft'}, 'kb_article.archive', {}, None)['enabled'] is False
