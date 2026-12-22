# ALLOW_RAW_SQL: P1 测试直插 cases / sales_orders / kb_articles 等事实表验证批量动作回执、导出脱敏审计与知识推荐反馈
# -*- coding: utf-8 -*-
"""Spec 1 T9/T10：批量动作 + 权限元数据 + 导出脱敏审计 + 知识推荐与反馈。"""
from __future__ import annotations

import io
import json
import sqlite3

import pytest
from flask import Flask

from meta.api.cs_workbench_api import (
    cs_workbench_bp,
    init_cs_workbench_api,
)
from meta.migrations import v611__cs_case_view as v611
from meta.migrations import v612__cs_permissions_and_roles as v612
from meta.services.auth_middleware import token_blacklist_service
from meta.services.helpdesk import HelpdeskService
from meta.services.omni_cs_action_service import (
    CsActionError,
    CsActionService,
)
from meta.services.omni_cs_workbench_service import CaseWorkbenchService
from meta.services.token_service import TokenService
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

AUTH = {'HTTP_AUTHORIZATION': 'Bearer cs-p1-token'}

TABLES = [
    'cases', 'case_types', 'case_lines', 'case_links', 'case_actions',
    'case_messages', 'case_evidence', 'tasks', 'audit_logs',
    'channel_after_sales', 'channel_order_exts',
    'sales_orders', 'sales_order_lines', 'parties', 'attachments',
    'attachment_links', 'menus', 'permissions', 'permission_sets',
    'permission_set_permissions', 'kb_articles', 'kb_article_feedback',
    'enum_types', 'enum_values',
]

CS_CONFIG = {
    'first_response_hours': 2,
    'close_after_days': 7,
    'reopen_days': 7,
    'csat_enabled': True,
    'close_codes': ['answered', 'transferred', 'no_response'],
    'kb_category': 'CUSTOMER_SERVICE',
    'reply_templates': [],
    'work_calendar': 'MON_FRI_9_18',
    'allowed_actions': [
        'claim', 'assign', 'escalate', 'helpdesk_resolve',
        'helpdesk_close', 'helpdesk_reopen',
    ],
}


def _conn():
    from meta.core import event_outbox as _event_outbox

    conn = sqlite3.connect(':memory:', isolation_level=None)
    create_tables(conn, TABLES)
    conn.executescript(_event_outbox.OUTBOX_DDL)
    for sql in (_event_outbox.OUTBOX_INDEX_DDL,
                _event_outbox.OUTBOX_DEDUPE_INDEX_DDL,
                _event_outbox.OUTBOX_PENDING_INDEX_DDL):
        conn.execute(sql)
    v611.migrate_conn(conn)
    v612.migrate_conn(conn)
    _seed(conn)
    return conn


def _seed(conn):
    conn.execute(
        'INSERT INTO case_types (id, code, name, domain, '
        'source_object_types, stages, allowed_action_codes, config, '
        'tenant_id) VALUES (10, ?, ?, ?, ?, ?, ?, ?, 1)',
        ('cs_kb', '知识咨询', 'ecommerce',
         json.dumps(['manual', 'sales_order']),
         json.dumps(['triage', 'assigned', 'in_progress',
                     'waiting_employee', 'resolved']),
         json.dumps([]), json.dumps(CS_CONFIG)))
    conn.execute(
        'INSERT INTO case_types (id, code, name, domain, '
        'source_object_types, stages, allowed_action_codes, config, '
        'tenant_id) VALUES (11, ?, ?, ?, ?, ?, ?, ?, 1)',
        ('cs_no_kb', '无知识分类', 'ecommerce',
         json.dumps(['manual']), json.dumps(['triage']),
         json.dumps([]), json.dumps({'allowed_actions': ['claim']})))
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, document_type_id, '
        'order_date, status, customer_account_id, contact_name_text, '
        'contact_phone_text, org_id, sales_org_id, currency_id, channel, '
        "tenant_id) VALUES (100, 'SO-100', 1, '2026-12-01', 'confirmed', "
        "5, '张三', '138-0013-8000', 1, 1, 1, 'ecommerce', 1)")
    cases = (
        (1, 'CS-K001', 10, 'cs_kb', 'sales_order', '100', 'open', None),
        (2, 'CS-K002', 10, 'cs_kb', 'manual', 'SRC-2', 'open', None),
        (3, 'CS-K003', 11, 'cs_no_kb', 'manual', 'SRC-3', 'open', None),
    )
    for case_id, case_no, type_id, type_code, src_type, src_id, status, owner in cases:
        conn.execute(
            'INSERT INTO cases (id, case_no, case_type_id, case_type_code, '
            'source_object_type, source_object_id, channel, title, status, '
            'stage, severity, owner_user_id, org_id, detected_at, opened_at, '
            'opened_by, first_response_due_at, due_at, doc_version, '
            'created_at, created_by, updated_at, updated_by, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, '
            "'2026-12-17 09:00:00', '2026-12-17 09:00:00', 'customer', "
            "'2099-01-01 00:00:00', '2099-01-01 00:00:00', 1, "
            "'2026-12-17 09:00:00', 'customer', '2026-12-17 09:00:00', "
            "'customer', 1)",
            (case_id, case_no, type_id, type_code, src_type, src_id,
             'AGENT', '工单 %s' % case_no, status, 'triage', 'minor', owner))
    articles = (
        # id, article_no, category, sensitivity, status, published_at, expires_at, tenant
        (1, 'KB-001', 'CUSTOMER_SERVICE', 'PUBLIC', 'published',
         '2026-12-15 10:00:00', None, 1),
        (2, 'KB-002', 'CUSTOMER_SERVICE', 'INTERNAL', 'published',
         '2026-12-14 10:00:00', '2099-12-31 00:00:00', 1),
        (3, 'KB-003', 'CUSTOMER_SERVICE', 'PUBLIC', 'draft',
         None, None, 1),
        (4, 'KB-004', 'CUSTOMER_SERVICE', 'HR_ONLY', 'published',
         '2026-12-13 10:00:00', None, 1),
        (5, 'KB-005', 'AFTER_SALE', 'PUBLIC', 'published',
         '2026-12-12 10:00:00', None, 1),
        (6, 'KB-006', 'CUSTOMER_SERVICE', 'PUBLIC', 'published',
         '2026-12-11 10:00:00', '2020-01-01 00:00:00', 1),
        (7, 'KB-007', 'CUSTOMER_SERVICE', 'PUBLIC', 'published',
         '2026-12-10 10:00:00', None, 2),
    )
    for (article_id, article_no, category, sensitivity, status,
         published_at, expires_at, tenant) in articles:
        conn.execute(
            'INSERT INTO kb_articles (id, article_no, title, summary, body, '
            'category_code, sensitivity, status, published_at, expires_at, '
            'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (article_id, article_no, '知识 %s' % article_no,
             '摘要 %s' % article_no, '正文', category, sensitivity, status,
             published_at, expires_at, tenant))
    enum_seed = {
        'case_evidence_scene': [('complaint', '客服投诉'),
                                ('inspection', '验货')],
        'case_evidence_type': [('TEXT', '文本'), ('IMAGE', '图片')],
        'case_evidence_result': [('PENDING', '待认定'),
                                 ('ACCEPTED', '采信')],
    }
    for enum_type_id, values in enum_seed.items():
        conn.execute(
            'INSERT INTO enum_types (id, name, category, mutability, '
            'description, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            (enum_type_id, enum_type_id, 'business', 'extensible',
             enum_type_id, '2026-12-17 00:00:00'))
        for seq, (code, name) in enumerate(values, start=1):
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (enum_type_id, code, name, code, seq,
                 '2026-12-17 00:00:00'))


@pytest.fixture
def env():
    conn = _conn()
    ds = MemDataSource(conn)
    yield ds, conn
    conn.close()


@pytest.fixture
def api(monkeypatch, env):
    ds, conn = env
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': 'cs_agent',
            'permissions': ['cs_workbench:view'], 'token_version': 0,
        }
    }
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_cs_workbench_api(ds)
    app.register_blueprint(cs_workbench_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    yield http, state, conn, ds
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# T9-1 权限元数据迁移 v612
# ─────────────────────────────────────────────────────────────────────────────

def test_v612_permissions_and_role_sets_idempotent_and_rollback(tmp_path):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    create_tables(conn, ['permissions', 'permission_sets',
                         'permission_set_permissions'])
    v612.migrate_conn(conn)
    codes = {row[0] for row in conn.execute(
        'SELECT code FROM permissions').fetchall()}
    assert set(c for c, _n, _r, _a in v612.PERMISSIONS) <= codes
    sets = {row[0] for row in conn.execute(
        'SELECT code FROM permission_sets').fetchall()}
    assert sets == {'cs_agent', 'cs_supervisor', 'after_sale_specialist',
                    'warehouse_receiver', 'cs_analyst'}
    grant_count = conn.execute(
        'SELECT COUNT(*) FROM permission_set_permissions').fetchone()[0]
    assert grant_count == sum(len(item[3]) for item in v612.ROLE_SETS)
    assert v612.verify_conn(conn) is True
    # 幂等：重复执行不再新增
    v612.migrate_conn(conn)
    assert conn.execute(
        'SELECT COUNT(*) FROM permission_set_permissions').fetchone()[0] == grant_count
    # 角色授权符合 §6.1
    sup = conn.execute(
        "SELECT p.code FROM permission_set_permissions sp "
        "JOIN permission_sets s ON s.id = sp.permission_set_id "
        "JOIN permissions p ON p.id = sp.permission_id "
        "WHERE s.code = 'cs_supervisor'").fetchall()
    sup_codes = {row[0] for row in sup}
    assert 'cs_workbench:export' in sup_codes
    assert 'cs_after_sale:refund_adjust' in sup_codes
    agent = {row[0] for row in conn.execute(
        "SELECT p.code FROM permission_set_permissions sp "
        "JOIN permission_sets s ON s.id = sp.permission_set_id "
        "JOIN permissions p ON p.id = sp.permission_id "
        "WHERE s.code = 'cs_agent'").fetchall()}
    assert 'cs_case:assign' not in agent
    assert 'cs_after_sale:submit' in agent
    # 回滚清理运行时权限与角色集，仅保留 v611 的 cs_workbench:view
    db_file = str(tmp_path / 'v612.db')
    disk = sqlite3.connect(db_file)
    create_tables(disk, ['permissions', 'permission_sets',
                         'permission_set_permissions'])
    v612.migrate_conn(disk)
    disk.commit()
    disk.close()
    assert v612.verify(db_file) is True
    assert v612.rollback(db_file) is True
    disk = sqlite3.connect(db_file)
    assert disk.execute(
        'SELECT COUNT(*) FROM permission_sets').fetchone()[0] == 0
    remaining = {row[0] for row in disk.execute(
        'SELECT code FROM permissions').fetchall()}
    assert remaining == {'cs_workbench:view'}
    disk.close()
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# T9-2 批量动作：逐条回执 / 部分失败 / 权限拒绝 / 幂等
# ─────────────────────────────────────────────────────────────────────────────

def test_bulk_actions_per_case_receipts(env):
    ds, _conn_obj = env
    svc = CsActionService(ds, helpdesk=HelpdeskService(ds))
    result = svc.bulk_submit(
        [1, 2, 999], 'claim', {'dedupe_key': 'bulk-claim-1'},
        actor='agent1', permissions=['cs_case:claim'])
    assert result['total'] == 3
    assert result['success_count'] == 2
    assert result['failure_count'] == 1
    by_case = {item['case_id']: item for item in result['results']}
    assert by_case[1]['ok'] is True and by_case[1]['action_id']
    assert by_case[2]['ok'] is True
    assert by_case[999]['ok'] is False
    assert by_case[999]['code'] == 'CS_CASE_NOT_FOUND'
    assert ds.query(
        'SELECT owner_user_id FROM cases WHERE id = 1')[0]['owner_user_id'] == 'agent1'
    assert ds.query(
        'SELECT owner_user_id FROM cases WHERE id = 2')[0]['owner_user_id'] == 'agent1'
    ledger = ds.query('SELECT case_id FROM case_actions')
    assert len(ledger) == 2
    # 幂等重放：同 dedupe_key 不重复落台账
    again = svc.bulk_submit(
        [1, 2], 'claim', {'dedupe_key': 'bulk-claim-1'},
        actor='agent1', permissions=['cs_case:claim'])
    assert again['success_count'] == 2
    assert all(item['idempotent'] for item in again['results'])
    assert len(ds.query('SELECT case_id FROM case_actions')) == 2
    # 无权限整批 403；未知动作 400
    with pytest.raises(CsActionError) as excinfo:
        svc.bulk_submit([1], 'claim', {}, actor='agent1',
                        permissions=['cs_case:reply'])
    assert excinfo.value.status == 403
    with pytest.raises(CsActionError) as excinfo:
        svc.bulk_submit([1], 'not_an_action', {}, actor='agent1',
                        permissions=['*'])
    assert excinfo.value.status == 400


def test_bulk_actions_http(api):
    client, state, _conn_obj, ds = api
    state['user']['permissions'] = ['cs_workbench:view', 'cs_case:claim']
    response = client.post(
        '/api/v1/cs/workbench/cases/bulk-actions',
        json={'action': 'claim', 'case_ids': [1, 2, 999],
              'payload': {'dedupe_key': 'http-bulk-1'}})
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['success_count'] == 2 and data['failure_count'] == 1
    # 无权限 → 403
    state['user']['permissions'] = ['cs_workbench:view']
    denied = client.post(
        '/api/v1/cs/workbench/cases/bulk-actions',
        json={'action': 'claim', 'case_ids': [1], 'payload': {}})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'CS_ACTION_FORBIDDEN'


# ─────────────────────────────────────────────────────────────────────────────
# T9-3 导出：权限门禁 + 脱敏投影 + 审计
# ─────────────────────────────────────────────────────────────────────────────

def test_export_requires_permission_and_audits(api):
    client, state, _conn_obj, ds = api
    denied = client.get('/api/v1/cs/workbench/cases/export')
    assert denied.status_code == 403
    state['user']['permissions'] = ['cs_workbench:view',
                                    'cs_workbench:export']
    response = client.get(
        '/api/v1/cs/workbench/cases/export?status=open')
    assert response.status_code == 200
    text = response.get_data(as_text=True).lstrip('\ufeff')
    lines = [line for line in text.strip().splitlines() if line]
    assert lines[0].startswith('case_no,')
    assert 'CS-K001' in text
    assert '张**' in text
    assert '张三' not in text
    assert '138-0013-8000' not in text
    assert 'customer_phone' not in lines[0]
    audits = ds.query(
        "SELECT action, extra_data, created_by FROM audit_logs "
        "WHERE object_type = 'cs_workbench_export'")
    assert len(audits) == 1
    assert audits[0]['action'] == 'export'
    assert json.loads(audits[0]['extra_data'])['count'] >= 1
    assert audits[0]['created_by'] == 'cs_agent'


# ─────────────────────────────────────────────────────────────────────────────
# T10 知识挂接：分类推荐 + 可见性过滤 + 反馈
# ─────────────────────────────────────────────────────────────────────────────

def test_knowledge_recommendation_follows_category_and_visibility(env):
    ds, _conn_obj = env
    service = CaseWorkbenchService(ds)
    detail = service.get_case_detail(1, tenant=1)
    found_ids = sorted(item['id'] for item in detail['knowledge'])
    # 仅 published + PUBLIC/INTERNAL + 未过期 + 租户1 + 匹配 CUSTOMER_SERVICE
    assert found_ids == [1, 2]
    assert all('body' not in item for item in detail['knowledge'])
    # 无 kb_category 配置 → 不推荐
    no_kb = service.get_case_detail(3, tenant=1)
    assert no_kb['knowledge'] == []


def test_knowledge_feedback_lands_in_table(env):
    ds, _conn_obj = env
    service = CaseWorkbenchService(ds)
    result = service.submit_knowledge_feedback(
        1, {'helpful': 1, 'query_text': '退货时效'},
        actor='agent1', tenant=1)
    assert result['source'] == 'CASE'
    rows = ds.query('SELECT * FROM kb_article_feedback')
    assert len(rows) == 1
    assert rows[0]['article_id'] == 1
    assert rows[0]['helpful'] == 1
    assert rows[0]['source'] == 'CASE'
    assert rows[0]['user_id'] == 'agent1'
    assert rows[0]['tenant_id'] == 1
    with pytest.raises(ValueError):
        service.submit_knowledge_feedback(
            1, {'helpful': 0, 'reason_code': 'BAD'}, actor='agent1', tenant=1)
    for hidden in (3, 4, 6, 7):
        with pytest.raises(LookupError):
            service.submit_knowledge_feedback(
                hidden, {'helpful': 0}, actor='agent1', tenant=1)
    assert len(ds.query('SELECT id FROM kb_article_feedback')) == 1


def test_knowledge_feedback_http(api):
    client, _state, _conn_obj, ds = api
    ok_resp = client.post(
        '/api/v1/cs/workbench/knowledge/1/feedback',
        json={'helpful': False, 'reason_code': 'OUTDATED'})
    assert ok_resp.status_code == 200
    data = ok_resp.get_json()['data']
    assert data['source'] == 'CASE'
    assert data['helpful'] == 0
    hidden = client.post(
        '/api/v1/cs/workbench/knowledge/3/feedback',
        json={'helpful': True})
    assert hidden.status_code == 404
    assert hidden.get_json()['code'] == 'CS_KNOWLEDGE_NOT_FOUND'
    invalid = client.post(
        '/api/v1/cs/workbench/knowledge/1/feedback',
        json={'helpful': 2})
    assert invalid.status_code == 400
    assert len(ds.query('SELECT id FROM kb_article_feedback')) == 1


# ─────────────────────────────────────────────────────────────────────────────
# 7. 侧栏详情 PII 明文权限 + 审计 / batch 路由别名
# ─────────────────────────────────────────────────────────────────────────────

def test_detail_pii_reveal_requires_permission_and_audits(api):
    client, state, _conn_obj, ds = api
    default = client.get('/api/v1/cs/workbench/cases/1')
    assert default.status_code == 200
    assert default.get_json()['data']['case'].get('customer_name') != '张三'
    denied = client.get(
        '/api/v1/cs/workbench/cases/1?reveal_sensitive=1')
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'CS_PII_REVEAL_FORBIDDEN'
    state['user']['permissions'] = ['cs_workbench:view', 'pii:view']
    revealed = client.get(
        '/api/v1/cs/workbench/cases/1?reveal_sensitive=1')
    assert revealed.status_code == 200
    case_data = revealed.get_json()['data']['case']
    assert case_data['customer_name'] == '张三'
    assert case_data['customer_phone'] == '138-0013-8000'
    audits = ds.query(
        "SELECT created_by, action FROM audit_logs "
        "WHERE object_type = 'cs_workbench_pii_reveal'")
    assert len(audits) == 1
    assert audits[0]['created_by'] == 'cs_agent'
    assert audits[0]['action'] == 'reveal'


def test_batch_route_alias(api):
    client, state, _conn_obj, _ds = api
    state['user']['permissions'] = ['cs_workbench:view', 'cs_case:claim']
    response = client.post(
        '/api/v1/cs/workbench/cases/batch',
        json={'action': 'claim', 'case_ids': [1],
              'payload': {'dedupe_key': 'alias-batch-1'}})
    assert response.status_code == 200
    assert response.get_json()['data']['success_count'] == 1


# ─────────────────────────────────────────────────────────────────────────────
# 8. 侧栏面板元数据接口：枚举选项 / 证据列表 / 知识列表 / 附件上传
# ─────────────────────────────────────────────────────────────────────────────

def test_sidebar_meta_options_and_lists(api):
    client, state, _conn_obj, _ds = api
    res = client.get('/api/v1/cs/workbench/evidence-options')
    assert res.status_code == 200
    options = res.get_json()['data']
    assert {'value': 'complaint', 'label': '客服投诉'} in options['scenes']
    assert {'value': 'IMAGE', 'label': '图片'} in options['evidence_types']
    assert any(item['value'] == 'PENDING' for item in options['results'])
    reasons = client.get(
        '/api/v1/cs/workbench/knowledge/options').get_json()['data']
    assert any(item['value'] == 'OUTDATED' for item in reasons['feedback_reasons'])
    # 知识列表接口
    klist = client.get('/api/v1/cs/workbench/cases/1/knowledge')
    assert klist.status_code == 200
    assert sorted(item['id'] for item in klist.get_json()['data']['items']) == [1, 2]
    # 提交举证 → 证据列表返回
    state['user']['permissions'] = ['cs_workbench:view', 'cs_evidence:submit']
    submitted = client.post(
        '/api/v1/cs/workbench/cases/1/actions/submit_evidence',
        json={'scene': 'complaint', 'evidence_type': 'TEXT',
              'content': '举证说明'})
    assert submitted.status_code == 200
    ev = client.get('/api/v1/cs/workbench/cases/1/evidence')
    assert ev.status_code == 200
    items = ev.get_json()['data']['items']
    assert len(items) == 1
    assert items[0]['scene'] == 'complaint'
    assert items[0]['evidence_type'] == 'TEXT'


def test_evidence_attachment_upload_permission_and_scope(api, monkeypatch):
    client, state, _conn_obj, _ds = api
    state['user']['permissions'] = ['cs_workbench:view', 'cs_evidence:submit']
    client.post(
        '/api/v1/cs/workbench/cases/1/actions/submit_evidence',
        json={'scene': 'complaint', 'evidence_type': 'TEXT',
              'content': '附件举证'})
    evidence_id = client.get(
        '/api/v1/cs/workbench/cases/1/evidence').get_json()['data']['items'][0]['id']
    captured = {}

    def fake_upload(file, target_type, target_id, **kwargs):
        captured.update({
            'file_name': file.filename,
            'target_type': target_type,
            'target_id': target_id,
            **kwargs
        })
        return {'id': 9, 'attachment_id': 8, 'file_name': file.filename}

    monkeypatch.setattr(
        'meta.api.cs_workbench_api.attachment_svc.upload_and_link', fake_upload)
    url = '/api/v1/cs/workbench/cases/1/evidence/%s/attachments' % evidence_id
    uploaded = client.post(
        url, data={'file': (io.BytesIO(b'abc'), 'proof.png'),
                   'link_role': 'supporting', 'category': 'other'},
        content_type='multipart/form-data')
    assert uploaded.status_code == 200
    assert captured['target_type'] == 'case_evidence'
    assert captured['target_id'] == evidence_id
    assert captured['file_name'] == 'proof.png'
    assert captured['link_role'] == 'supporting'
    assert captured['user']['is_admin'] is True
    # 无权限 403
    state['user']['permissions'] = ['cs_workbench:view']
    denied = client.post(
        url, data={'file': (io.BytesIO(b'abc'), 'proof.png')},
        content_type='multipart/form-data')
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'CS_EVIDENCE_UPLOAD_FORBIDDEN'
    # 非本案例证据 404
    state['user']['permissions'] = ['cs_workbench:view', 'cs_evidence:submit']
    missing = client.post(
        '/api/v1/cs/workbench/cases/1/evidence/99999/attachments',
        data={'file': (io.BytesIO(b'abc'), 'proof.png')},
        content_type='multipart/form-data')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'CS_EVIDENCE_NOT_FOUND'

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
