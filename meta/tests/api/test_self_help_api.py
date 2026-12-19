# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试用隔离临时库直接建表、造数与断言内部备注未下发
"""[B6-T4] 员工帮助中心自助 API 契约（A-1 / A-4 / A-7 / A-9）。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §4.1 / §9 T4

覆盖:
  1) 知识文章：员工侧仅见 PUBLIC/INTERNAL 已发布；详情浏览数 +1；
     隐藏文章按 404；反馈写事件且同日同人同文去重
  2) 工单：建单强制 opened_by=当前用户 / channel=PORTAL / 非机密；
     我的工单仅本人；详情仅 PUBLIC 消息（内部备注永不序列化）
  3) 生命周期：员工关闭（resolved 后）/ 重开 / CSAT（一次），他人不可见
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from flask import Flask

from meta.api.self_service_api import init_self_service_api, self_service_bp
from meta.core.event_outbox import ensure_outbox_table
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import auth_middleware as auth_mw
from meta.services.helpdesk import HelpdeskService
from meta.services.kb_article_service import KbArticleService
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

DEFAULT_USER = {'user_id': 1, 'username': 'zhangsan', 'display_name': '张三'}

TABLES = [
    'users', 'person_profiles', 'employees', 'assignment',
    'cases', 'case_lines', 'case_actions', 'case_links', 'case_messages',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values',
    'enum_types', 'enum_values', 'work_orders',
    'kb_articles', 'kb_article_feedback',
]

HR_CONFIG = {
    'first_response_hours': 8,
    'close_after_days': 7,
    'reopen_days': 7,
    'csat_enabled': True,
    'close_codes': ['resolved_no_action', 'accepted', 'other'],
    'kb_category': 'POLICY',
    'eligible_org_types': [],
    'reply_templates': [],
    'work_calendar': 'MON_FRI_9_18',
    'allowed_actions': [
        'claim', 'assign', 'escalate', 'helpdesk_resolve',
        'helpdesk_close', 'helpdesk_reopen'],
}


class _FakeTokenService:
    user = dict(DEFAULT_USER)

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    _FakeTokenService.user = dict(DEFAULT_USER)
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setenv('APP_ENV', 'test')


def _type_values(code, seq_id):
    return {
        'tenant_id': 1, 'code': code, 'name': code, 'domain': 'hr',
        'source_object_types': '["employee","manual"]',
        'default_severity': 'minor',
        'stages': json.dumps(
            ['triage', 'assigned', 'in_progress', 'waiting_employee',
             'resolved']),
        'allowed_action_codes': '[]',
        'default_action_by_reason': '{}',
        'liability_mode': 'none',
        'liability_party_types': '[]',
        'approval_action_codes': '[]',
        'approval_rules': '[]',
        'due_days': 5, 'action_due_days': 2, 'verification_days': 7,
        'close_requires_verification': 0, 'allow_close_with_open_order': 0,
        'close_evidence_required': 0, 'is_close_code_required': 0,
        'number_sequence_id': seq_id,
        'config': json.dumps(HR_CONFIG),
        'status': 'active', 'sort_order': 60, 'description': code,
    }


@pytest.fixture()
def world(tmp_path, monkeypatch):
    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / 'self_help.db'))
    ds.execute('PRAGMA foreign_keys = OFF')
    create_tables(ds, TABLES, with_indexes=True)
    ensure_outbox_table(ds)

    ds.execute(
        "INSERT INTO users (id, username, email, display_name, party_id, "
        "tenant_id) VALUES (1, 'zhangsan', 'z@example.com', '张三', 101, 1)")
    ds.execute(
        "INSERT INTO person_profiles (id, party_id, mobile, email, tenant_id) "
        "VALUES (11, 101, '13800001234', 'me@example.com', 1)")
    ds.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, "
        "user_id, org_id, location_id, position, job_grade, employment_type, "
        "status, hire_date, tenant_id) VALUES (21, 'E0001', '张三', 11, 1, 9, "
        "5, '工程师', 'P5', 'full_time', 'active', '2020-01-01', 1)")
    ds.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, "
        "location_id, assignment_type, is_primary, status, "
        "effective_start_date, tenant_id) VALUES (31, 21, 7, 5, 'primary', "
        "1, 'active', '2020-01-01', 1)")
    case_seq = insert(
        ds, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}', date_field='detected_date',
        start_value=1, on_exhaust='error', status='active').lastrowid
    insert(ds, 'number_sequences', tenant_id=1, code='KB', name='知识文章编号',
           pattern='KB-{DATE:yyyymm}-{SEQ:4}', date_field='created_at',
           start_value=1, on_exhaust='error', status='active')
    insert(ds, 'case_types',
           **_type_values('HR_POLICY_INQUIRY', case_seq))
    ds.commit()

    app = Flask(__name__)
    app.config['TESTING'] = True
    init_self_service_api(ds)
    app.register_blueprint(self_service_bp)

    yield SimpleNamespace(client=app.test_client(), ds=ds,
                          kb=KbArticleService(ds), helpdesk=HelpdeskService(ds))
    ds.disconnect()


def _published_article(kb, title, **extra):
    payload = {
        'title': title,
        'summary': '摘要',
        'body': '正文',
        'category_code': 'POLICY',
        'sensitivity': 'PUBLIC',
    }
    payload.update(extra)
    article = kb.create_article(payload, actor='hr1')
    kb.submit_review(article['id'], actor='hr1')
    return kb.publish(article['id'], actor='hr1')


# ── 1. 知识文章：可见性 / 详情 / 反馈 ───────────────────────────────────────

def test_help_articles_visibility_detail_and_feedback(world):
    client = world.client
    public = _published_article(world.kb, '年假规则')
    hr_only = _published_article(world.kb, 'HR 内部口径', sensitivity='HR_ONLY')

    resp = client.get('/api/v1/self/help/articles')
    assert resp.status_code == 200
    items = resp.get_json()['data']['items']
    assert [row['id'] for row in items] == [public['id']]

    resp = client.get('/api/v1/self/help/articles/{0}'.format(hr_only['id']))
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'KB_ARTICLE_NOT_FOUND'

    resp = client.get('/api/v1/self/help/articles/{0}'.format(public['id']))
    assert resp.status_code == 200
    assert resp.get_json()['data']['view_count'] == 1

    resp = client.post(
        '/api/v1/self/help/articles/{0}/feedback'.format(public['id']),
        json={'helpful': False, 'reason_code': 'OUTDATED',
              'query_text': '年假', 'source': 'SEARCH'})
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['deduplicated'] is False
    assert data['user_id'] == '1'
    first_id = data['id']

    # 同日同人同文只计一次
    resp = client.post(
        '/api/v1/self/help/articles/{0}/feedback'.format(public['id']),
        json={'helpful': True, 'source': 'ARTICLE'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['deduplicated'] is True
    assert resp.get_json()['data']['id'] == first_id
    rows = world.ds.query(
        'SELECT * FROM kb_article_feedback WHERE tenant_id = ? AND article_id = ?',
        [1, public['id']])
    assert len(rows) == 1

    resp = client.post(
        '/api/v1/self/help/articles/{0}/feedback'.format(public['id']),
        json={'helpful': 'maybe'})
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'KB_FEEDBACK_INVALID'


# ── 2. 建单 / 我的工单 / 详情过滤 ────────────────────────────────────────────

def test_help_case_open_list_detail_and_internal_filter(world):
    client = world.client
    resp = client.post('/api/v1/self/help/cases', json={
        'type': 'HR_POLICY_INQUIRY',
        'title': '年假怎么算',
        'description': '想了解年假结转规则',
    })
    assert resp.status_code == 200
    case = resp.get_json()['data']['case']
    assert case['opened_by'] == '1'
    assert case['channel'] == 'PORTAL'
    assert case['status'] == 'open'
    assert case['stage'] == 'triage'
    assert case['confidential'] == 0
    assert case['first_response_due_at']
    case_id = case['id']

    resp = client.get('/api/v1/self/help/cases')
    assert resp.status_code == 200
    assert [row['id'] for row in resp.get_json()['data']['items']] == [case_id]

    # 代理内部备注 + 公开回复
    world.helpdesk.add_internal_note(case_id, '内部备注：核对细则', actor='hr1')
    world.helpdesk.post_message(
        case_id, '年假按司龄计算', direction='AGENT', actor='hr1')

    resp = client.get('/api/v1/self/help/cases/{0}'.format(case_id))
    assert resp.status_code == 200
    data = resp.get_json()['data']
    bodies = [msg['body'] for msg in data['messages']]
    assert bodies == ['想了解年假结转规则', '年假按司龄计算']
    assert all(msg['visibility'] == 'PUBLIC' for msg in data['messages'])
    raw = resp.get_data(as_text=True)
    assert '内部备注：核对细则' not in raw
    assert data['csat']['enabled'] is True
    assert data['csat']['submitted'] is False
    actions = {item['code']: item for item in data['available_actions']}
    assert actions['close']['enabled'] is False
    assert actions['csat']['enabled'] is False

    # 他人创建的工单：列表不可见，详情/回复按不存在处理
    other = world.helpdesk.employee_open_ticket(
        {'case_type_code': 'HR_POLICY_INQUIRY', 'title': '他人问题'},
        opened_by='2', author_name='李四')
    resp = client.get('/api/v1/self/help/cases')
    assert [row['id'] for row in resp.get_json()['data']['items']] == [case_id]
    resp = client.get('/api/v1/self/help/cases/{0}'.format(other['id']))
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'HELPDESK_CASE_NOT_FOUND'
    resp = client.post(
        '/api/v1/self/help/cases/{0}/messages'.format(other['id']),
        json={'body': '越权回复'})
    assert resp.status_code == 404
    resp = client.post(
        '/api/v1/self/help/cases/{0}/close'.format(other['id']))
    assert resp.status_code == 404

    # 员工回复强制 PUBLIC
    resp = client.post(
        '/api/v1/self/help/cases/{0}/messages'.format(case_id),
        json={'body': '谢谢，我去看看'})
    assert resp.status_code == 200
    message = resp.get_json()['data']['message']
    assert message['visibility'] == 'PUBLIC'
    assert message['direction'] == 'EMPLOYEE'


# ── 3. 员工关闭 / 重开 / CSAT ────────────────────────────────────────────────

def test_help_case_close_reopen_csat(world):
    client = world.client
    resp = client.post('/api/v1/self/help/cases', json={
        'type': 'HR_POLICY_INQUIRY',
        'title': '报销进度', 'description': '上个月报销还没到账',
    })
    assert resp.status_code == 200
    case_id = resp.get_json()['data']['case']['id']

    # 未解决前不可关闭
    resp = client.post('/api/v1/self/help/cases/{0}/close'.format(case_id))
    assert resp.status_code == 400

    world.helpdesk.resolve(case_id, '已核对并处理', actor='hr1')
    resp = client.get('/api/v1/self/help/cases/{0}'.format(case_id))
    actions = {item['code']: item
               for item in resp.get_json()['data']['available_actions']}
    assert actions['close']['enabled'] is True
    assert actions['csat']['enabled'] is True

    resp = client.post('/api/v1/self/help/cases/{0}/close'.format(case_id))
    assert resp.status_code == 200
    assert resp.get_json()['data']['case']['status'] == 'closed'

    resp = client.post(
        '/api/v1/self/help/cases/{0}/reopen'.format(case_id),
        json={'reason': '问题再次出现'})
    assert resp.status_code == 200
    reopened = resp.get_json()['data']['case']
    assert reopened['status'] == 'in_progress'
    assert reopened['reopen_count'] == 1

    world.helpdesk.resolve(case_id, '再次处理完成', actor='hr1')
    resp = client.post(
        '/api/v1/self/help/cases/{0}/csat'.format(case_id),
        json={'score': 5, 'comment': '响应很快'})
    assert resp.status_code == 200
    case = resp.get_json()['data']['case']
    assert case['csat_score'] == 5
    assert case['csat_comment'] == '响应很快'
    assert case['csat_submitted_at']

    # 只能提交一次
    resp = client.post(
        '/api/v1/self/help/cases/{0}/csat'.format(case_id),
        json={'score': 1})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'HELPDESK_CSAT_DUPLICATE'

    resp = client.get('/api/v1/self/help/cases/{0}'.format(case_id))
    data = resp.get_json()['data']
    assert data['csat']['submitted'] is True
    assert data['csat']['score'] == 5
    actions = {item['code']: item for item in data['available_actions']}
    assert actions['csat']['enabled'] is False
