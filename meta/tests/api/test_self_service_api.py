# -*- coding: utf-8 -*-
"""T5: 员工自助门户 HTTP 契约（/api/v1/self/*）与越权矩阵。

覆盖: 403/403/409 身份解析、目录过滤、档案 L2 掩码、
      提交/列表（键集）/详情/撤销/下载归属、读接口不改状态。
"""
# ALLOW_RAW_SQL: 本测试用隔离临时库直接建表与造数。
# ALLOW_SQLITE_SYNTAX: 批230 双后端化：自助门户 HTTP 契约使用隔离临时 SQLite 库，PG 下模块级 skip

import io
import os
import re
import shutil
import sqlite3
from pathlib import Path
from datetime import date, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from meta.tests import test_db_support as _b230_tds
from flask import Flask

from meta.api import self_service_api
from meta.api.self_service_api import self_service_bp, init_self_service_api
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import attachment_storage
from meta.services import auth_middleware as auth_mw
from meta.tests.shared.schema_subset import create_tables

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b230_tds.current_backend() != 'sqlite',
        reason='批230: 自助门户 HTTP 契约使用隔离临时 SQLite 库，PG 下模块级 skip'),
]

DEFAULT_USER = {'user_id': 1, 'username': 'zhangsan', 'display_name': '张三'}

TABLES = [
    'users', 'person_profiles', 'employees', 'assignment',
    'person_contacts', 'dependents', 'person_identifications',
    'qualification_holdings', 'qualification_defs', 'service_catalog_items',
    'service_requests',
    'service_request_lines', 'person_change_request_lines', 'tasks',
    'person_documents', 'person_document_types', 'background_checks',
    'occupational_health_exams', 'safety_permits',
    'payroll_result_batches', 'payroll_result_lines', 'payslips',
]

_HR_CHANGE = 'HR_PROFILE_CHANGE'
_HR_CERT = 'HR_EMPLOYMENT_CERT'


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
    # 绕过 HTTP 头解析：测试客户端统一携带固定 token
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setenv('APP_ENV', 'test')
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')
    # 审批任务创建不涉及本次被测链路
    monkeypatch.setattr(
        'meta.services.approval_task_service.ApprovalTaskService.create_task',
        lambda self, *args, **kwargs: 'task-1')


def _seed(conn):
    conn.execute(
        "INSERT INTO users (id, username, email, display_name, party_id, "
        "tenant_id) VALUES (1, 'zhangsan', 'z@example.com', '张三', 101, 1)")
    conn.execute(
        "INSERT INTO person_profiles (id, party_id, mobile, email, tenant_id) "
        "VALUES (11, 101, '13800001234', 'me@example.com', 1)")
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, "
        "user_id, org_id, location_id, position, job_grade, employment_type, "
        "status, hire_date, tenant_id) VALUES (21, 'E0001', '张三', 11, 1, 9, "
        "5, '工程师', 'P5', 'full_time', 'active', '2020-01-01', 1)")
    conn.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, "
        "location_id, assignment_type, is_primary, status, "
        "effective_start_date, tenant_id) VALUES (31, 21, 7, 5, 'primary', "
        "1, 'active', '2020-01-01', 1)")
    conn.execute(
        "INSERT INTO person_contacts (id, person_id, contact_type, value, "
        "is_primary, is_verified, effective_start_date, tenant_id) "
        "VALUES (41, 101, 'mobile', '13900002222', 1, 1, '2024-01-01', 1)")
    conn.execute(
        "INSERT INTO person_identifications (id, person_id, id_type, "
        "id_number_encrypted, id_number_hash, id_number_last4, "
        "issuing_country, issue_date, status, tenant_id) VALUES (51, 101, "
        "'national_id', 'cipher', 'hash', '1234', 'CHN', '2010-01-01', "
        "'active', 1)")
    conn.executemany(
        "INSERT INTO service_catalog_items (id, code, name, status, "
        "default_provider_org_id, requires_approval, tenant_id) "
        "VALUES (?, ?, ?, ?, 55, ?, 1)",
        [
            (61, _HR_CHANGE, '个人信息变更', 'active', 1),
            (62, _HR_CERT, '在职证明', 'active', 1),
            (63, 'IT_EQUIPMENT', 'IT 设备申领', 'active', 1),
            (64, 'HR_ARCHIVED', '已下线服务', 'inactive', 1),
        ])
    conn.execute(
        "INSERT INTO person_document_types (tenant_id, code, name, category, "
        "number_prefix, validity_months, template_code, is_self_service, "
        "status) VALUES (1, 'employment_certificate', '在职证明', "
        "'certificate', 'EC', 1, 'employment_certificate.v1', 1, 'active')")
    # 他人申请（不可见）
    conn.execute(
        "INSERT INTO service_requests (id, request_no, title, status, "
        "requester_org_id, provider_org_id, requester_party_id, tenant_id) "
        "VALUES (71, 'SR-OTHER', '他人申请', 'submitted', 7, 55, 999, 1)")
    # [B6/T5] 工资条：81/82 本人已发布（按周期倒序），83 已撤销，84 他人
    conn.executemany(
        "INSERT INTO payslips (id, batch_id, employee_id, period_code, "
        "period_start, period_end, currency, gross_amount, deduction_amount, "
        "net_amount, status, published_at, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        [
            (81, 301, 21, 'PC-2026-11', '2026-11-01', '2026-11-30', 'CNY',
             10000, 2000, 8000, 'PUBLISHED', '2026-12-05 09:00:00'),
            (82, 302, 21, 'PC-2026-10', '2026-10-01', '2026-10-31', 'CNY',
             9800, 1900, 7900, 'PUBLISHED', '2026-11-05 09:00:00'),
            (83, 303, 21, 'PC-2026-09', '2026-09-01', '2026-09-30', 'CNY',
             9600, 1800, 7800, 'REVOKED', '2026-10-05 09:00:00'),
            (84, 304, 999, 'PC-2026-11', '2026-11-01', '2026-11-30', 'CNY',
             20000, 4000, 16000, 'PUBLISHED', '2026-12-05 09:00:00'),
        ])
    conn.executemany(
        "INSERT INTO payroll_result_lines (id, batch_id, employee_id, "
        "employee_no, item_code, item_name, category, quantity, unit, amount, "
        "currency, payslip_id, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        [
            (91, 301, 21, 'E0001', 'BASIC', '基本工资', 'EARNING', 1.0,
             'AMOUNT', 10000, 'CNY', 81),
            (92, 301, 21, 'E0001', 'TAX', '个人所得税', 'DEDUCTION', None,
             None, 2000, 'CNY', 81),
            (93, 301, 21, 'E0001', 'PENSION_ER', '养老（单位）', 'EMPLOYER_COST',
             None, None, 1600, 'CNY', 81),
            (94, 301, 21, 'E0001', 'HEADCOUNT', '人数统计', 'STATISTIC', None,
             None, 1, 'CNY', 81),
            (95, 303, 21, 'E0001', 'BASIC', '基本工资', 'EARNING', 1.0,
             'AMOUNT', 9600, 'CNY', 83),
        ])
    conn.commit()


@pytest.fixture(scope='module')
def _db_template(tmp_path_factory):
    """建表 + 种数据的模板库：模块内只跑一次。

    [TEST-EFF 2026-12-11] 原先每个用例 create_tables(19 张) + 种子数据（约 0.5s/例），
    改为模板 + 文件拷贝，用例间仍是独立库文件。
    """
    path = tmp_path_factory.mktemp('self_service_tpl') / 'self_service.db'
    conn = sqlite3.connect(str(path))
    try:
        create_tables(conn, TABLES)
        _seed(conn)
    finally:
        conn.close()
    return path


@pytest.fixture()
def world(tmp_path, monkeypatch, _db_template):
    db_path = tmp_path / 'self_service.db'
    shutil.copyfile(str(_db_template), str(db_path))

    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(tmp_path / 'uploads'))
    attachment_storage.reset()
    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    # 隔离库只建被测表：关闭外键解析，避免引用表缺失干扰
    adapter.execute('PRAGMA foreign_keys=OFF')

    app = Flask(__name__)
    app.config['TESTING'] = True
    init_self_service_api(adapter)
    app.register_blueprint(self_service_bp)

    yield SimpleNamespace(client=app.test_client(), ds=adapter,
                          db_path=str(db_path))
    adapter.disconnect()
    attachment_storage.reset()


def _sql(db_path, sql, params=()):
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.fetchall()
    finally:
        conn.close()


def _submit(world, code=_HR_CHANGE, changes=None):
    return world.client.post('/api/v1/self/requests', json={
        'catalog_code': code,
        'changes': changes if changes is not None else [{
            'target_object': 'person_contact',
            'change_action': 'create',
            'new_value': {'contact_type': 'mobile', 'value': '13700001111',
                          'is_primary': True},
        }],
    })


# --------------------------------------------------------------- 身份解析

def test_no_party_returns_403(world):
    _sql(world.db_path, 'UPDATE users SET party_id = NULL WHERE id = 1')
    resp = world.client.get('/api/v1/self/catalog')
    assert resp.status_code == 403
    assert resp.get_json()['code'] == 'SELF_NO_PARTY'


def test_not_employed_returns_403(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'inactive' WHERE id = 21")
    resp = world.client.get('/api/v1/self/profile')
    assert resp.status_code == 403
    assert resp.get_json()['code'] == 'SELF_NOT_EMPLOYED'


def test_terminated_profile_returns_empty_shell(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'terminated', "
         "termination_date = '2026-12-01' WHERE id = 21")
    resp = world.client.get('/api/v1/self/profile')
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert {
        'basic': data['basic'],
        'profile': data['profile'],
        'contacts': data['contacts'],
        'dependents': data['dependents'],
        'identifications': data['identifications'],
        'qualifications': data['qualifications'],
        'compliance_overview': data['compliance_overview'],
    } == {
        'basic': {},
        'profile': {},
        'contacts': [],
        'dependents': [],
        'identifications': [],
        'qualifications': [],
        'compliance_overview': {},
    }
    # [HCM P1 T14] 空壳同样下发描述（payload 为空 → 不裁剪列 / 字段）
    assert data['detail_facets']
    assert [col['field'] for col in data['contact_columns']] == [
        'contact_type', 'value', 'is_primary', 'is_verified']


def test_terminated_can_read_my_requests(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'terminated', "
         "termination_date = '2026-12-01' WHERE id = 21")
    resp = world.client.get('/api/v1/self/requests')
    assert resp.status_code == 200
    assert resp.get_json()['data']['items'] == []


def test_terminated_submit_non_exit_catalog_rejected(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'terminated', "
         "termination_date = '2026-12-01' WHERE id = 21")
    resp = world.client.post(
        '/api/v1/self/requests',
        json={'catalog_code': _HR_CERT, 'purpose': 'employment'})
    assert resp.status_code == 422
    assert resp.get_json()['code'] == 'SELF_EXIT_ONLY_CERT'


def test_ambiguous_assignment_returns_409(world):
    _sql(world.db_path,
         "INSERT INTO assignment (id, employment_id, org_unit_id, "
         "assignment_type, is_primary, status, effective_start_date, "
         "tenant_id) VALUES (32, 21, 8, 'primary', 1, 'active', "
         "'2021-01-01', 1)")
    resp = world.client.get('/api/v1/self/catalog')
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'SELF_ASSIGNMENT_AMBIGUOUS'


# --------------------------------------------------------------- 目录/档案

def test_catalog_lists_active_with_availability(world):
    resp = world.client.get('/api/v1/self/catalog')
    assert resp.status_code == 200
    items = resp.get_json()['data']['items']
    assert [(item['code'], item['available']) for item in items] == [
        (_HR_CHANGE, True), (_HR_CERT, True), ('IT_EQUIPMENT', False),
    ]


def test_profile_masks_l2_and_hides_l3(world):
    resp = world.client.get('/api/v1/self/profile')
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['profile']['mobile'] == '13900002222'
    assert data['contacts'][0]['value'] == '13900002222'
    ident = data['identifications'][0]
    assert 'id_number_encrypted' not in ident
    assert 'id_number_hash' not in ident
    assert str(ident['id_number_masked']).endswith('1234')
    # [HCM P1 T14] 列描述取 YAML；证件号列展示值回落脱敏字段
    id_column = [col for col in data['identification_columns']
                 if col['field'] == 'id_number_last4'][0]
    assert id_column['display_field'] == 'id_number_masked'
    facet_fields = [field['field'] for facet in data['detail_facets']
                    for field in facet['fields']]
    assert 'mobile' in facet_fields and 'email' in facet_fields
    # 自助档案不展示裸外键
    assert not [code for code in facet_fields if code.endswith('_id')]


# --------------------------------------------------------------- 提交/列表

def test_submit_returns_submitted_with_task(world):
    resp = _submit(world)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['status'] == 'submitted'
    assert data['approval_task_id'] == 'task-1'
    rows = _sql(world.db_path,
                'SELECT status, requester_party_id FROM service_requests '
                'WHERE id = ?', (data['request_id'],))
    assert rows == [('submitted', 101)]
    details = _sql(world.db_path,
                   'SELECT target_object, change_action, apply_status '
                   'FROM person_change_request_lines')
    assert details == [('person_contact', 'create', 'pending')]


def test_submit_inactive_catalog_rejected(world):
    resp = _submit(world, code='HR_ARCHIVED', changes=[])
    assert resp.status_code == 422
    assert resp.get_json()['code'] == 'SELF_CATALOG_INACTIVE'


def test_submit_non_hr_catalog_rejected(world):
    resp = _submit(world, code='IT_EQUIPMENT', changes=[])
    assert resp.status_code == 503
    assert resp.get_json()['code'] == 'SELF_HANDLER_MISSING'


def test_list_requests_only_mine_and_keyset(world):
    first = _submit(world).get_json()['data']['request_id']
    second = _submit(world).get_json()['data']['request_id']

    resp = world.client.get('/api/v1/self/requests?limit=1')
    data = resp.get_json()['data']
    assert [item['id'] for item in data['items']] == [second]
    assert data['next_cursor'] == second
    # [HCM P1 T14] 列表列由 YAML 派生，且按端点 payload 裁剪（无 org / party 外键列）
    assert [col['field'] for col in data['list_columns']] == [
        'request_no', 'title', 'priority', 'status', 'created_at']
    status_col = [col for col in data['list_columns']
                  if col['field'] == 'status'][0]
    assert any(opt['label'] == '已提交' for opt in status_col['enum_values'])

    resp = world.client.get(
        '/api/v1/self/requests?limit=1&cursor=%d' % second)
    data = resp.get_json()['data']
    assert [item['id'] for item in data['items']] == [first]

    ids = [item['id'] for item in
           world.client.get('/api/v1/self/requests').get_json()['data']['items']]
    assert ids == [second, first]  # 不含他人申请 71


def test_detail_other_request_404(world):
    resp = world.client.get('/api/v1/self/requests/71')
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'SELF_REQUEST_NOT_FOUND'


def test_detail_includes_line_catalog_and_current_value(world):
    created = _submit(world).get_json()['data']['request_id']
    # 追加一条 update 明细（目标为本人既有联系方式），验证前值批量取受控行
    line_id = _sql(world.db_path,
                   'SELECT id FROM service_request_lines WHERE request_id = ?',
                   (created,))[0][0]
    _sql(world.db_path,
         "INSERT INTO person_change_request_lines (request_line_id, seq, "
         "target_object, target_id, change_action, field_name, new_value, "
         "apply_status, tenant_id) VALUES (?, 2, 'person_contact', 41, "
         "'update', 'value', '13911113333', 'pending', 1)", (line_id,))

    resp = world.client.get('/api/v1/self/requests/%d' % created)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    line = data['lines'][0]
    assert line['catalog_code'] == _HR_CHANGE
    assert len(line['details']) == 2
    update = [item for item in line['details']
              if item['change_action'] == 'update'][0]
    assert update['current_value'] == '13900002222'
    assert data['documents'] == []
    # [HCM P1 T14] 详情端点同时下发分区与三张子表 / 变更行列描述
    assert [facet['key'] for facet in data['detail_facets']]
    assert [col['field'] for col in data['line_columns']] == [
        'line_no', 'catalog_item_id', 'description', 'status']
    line_catalog = [col for col in data['line_columns']
                    if col['field'] == 'catalog_item_id'][0]
    assert line_catalog['display_field'] == 'catalog_name'
    assert [col['field'] for col in data['change_columns']] == [
        'target_object', 'change_action', 'field_name', 'new_value',
        'apply_status']
    assert [col['field'] for col in data['task_columns']] == [
        'title', 'status', 'created_at', 'finished_at']
    assert [col['field'] for col in data['document_columns']] == [
        'document_no', 'issue_date', 'expiry_date', 'status']


# --------------------------------------------------------------- 撤销

def test_cancel_submitted_then_conflict(world):
    request_id = _submit(world).get_json()['data']['request_id']

    resp = world.client.post('/api/v1/self/requests/%d/cancel' % request_id)
    assert resp.status_code == 200
    assert resp.get_json()['data']['status'] == 'cancelled'

    resp = world.client.post('/api/v1/self/requests/%d/cancel' % request_id)
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'SELF_REQUEST_CANNOT_CANCEL'


def test_cancel_approved_rejected(world):
    request_id = _submit(world).get_json()['data']['request_id']
    _sql(world.db_path,
         "UPDATE service_requests SET status = 'approved' WHERE id = ?",
         (request_id,))

    resp = world.client.post('/api/v1/self/requests/%d/cancel' % request_id)
    assert resp.status_code == 409


# --------------------------------------------------------------- 下载

def _seed_document(world, *, person_id=101, request_id=None, legacy=False):
    storage = attachment_storage.get_storage()
    blob = storage.save(io.BytesIO(b'<html>certificate</html>'),
                        max_bytes=1024, tenant_id=1)
    _sql(world.db_path,
         "INSERT INTO person_documents (id, person_id, document_type_code, "
         "document_no, document_ref, source_request_id, status, tenant_id) "
         "VALUES (81, ?, 'employment_certificate', 'EC-0001', ?, ?, 'active', 1)",
         (person_id, blob.storage_key, None if legacy else request_id))
    return 81


def _complete(world, request_id):
    _sql(world.db_path,
         "UPDATE service_requests SET status = 'completed' WHERE id = ?",
         (request_id,))


def test_download_requires_ownership(world):
    request_id = _submit(world).get_json()['data']['request_id']
    _complete(world, request_id)
    doc_id = _seed_document(world, request_id=request_id)

    resp = world.client.get(
        '/api/v1/self/requests/%d/documents/%d/download'
        % (request_id, doc_id))
    assert resp.status_code == 200
    assert b'certificate' in resp.data
    assert resp.headers['Cache-Control'] == 'no-store'
    assert resp.headers['Content-Type'].startswith('text/html')
    # 文件名取类型 name + 文书编号，且对中文做 RFC 5987 编码
    assert "filename*=UTF-8''" in resp.headers['Content-Disposition']
    assert quote('在职证明-EC-0001.html') in resp.headers['Content-Disposition']

    # 他人文书：伪造 person_id 归属他人 → 404
    _sql(world.db_path,
         'UPDATE person_documents SET person_id = 999 WHERE id = ?', (doc_id,))
    resp = world.client.get(
        '/api/v1/self/requests/%d/documents/%d/download'
        % (request_id, doc_id))
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'SELF_DOCUMENT_NOT_FOUND'


def test_download_cross_request_returns_404(world):
    request_a = _submit(world).get_json()['data']['request_id']
    request_b = _submit(world).get_json()['data']['request_id']
    _complete(world, request_a)
    _complete(world, request_b)
    doc_id = _seed_document(world, request_id=request_b)

    resp = world.client.get(
        '/api/v1/self/requests/%d/documents/%d/download'
        % (request_a, doc_id))
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'SELF_DOCUMENT_NOT_FOUND'


def test_download_before_completion_returns_404(world):
    request_id = _submit(world).get_json()['data']['request_id']
    doc_id = _seed_document(world, request_id=request_id)

    resp = world.client.get(
        '/api/v1/self/requests/%d/documents/%d/download'
        % (request_id, doc_id))
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'SELF_DOCUMENT_NOT_FOUND'


def test_download_legacy_document_falls_back_and_marks_flag(world):
    request_id = _submit(world).get_json()['data']['request_id']
    _complete(world, request_id)
    doc_id = _seed_document(world, legacy=True)

    resp = world.client.get(
        '/api/v1/self/requests/%d/documents/%d/download'
        % (request_id, doc_id))
    assert resp.status_code == 200
    assert resp.headers['X-Document-Legacy'] == 'true'


def test_download_twice_does_not_rerender(world):
    request_id = _submit(world).get_json()['data']['request_id']
    _complete(world, request_id)
    doc_id = _seed_document(world, request_id=request_id)
    before = _sql(world.db_path,
                  'SELECT * FROM person_documents WHERE id = ?', (doc_id,))
    url = '/api/v1/self/requests/%d/documents/%d/download' % (
        request_id, doc_id)

    first = world.client.get(url)
    first_data = first.data
    second = world.client.get(url)
    second_data = second.data
    assert first_data == second_data == b'<html>certificate</html>'
    after = _sql(world.db_path,
                 'SELECT * FROM person_documents WHERE id = ?', (doc_id,))
    assert after == before


# --------------------------------------------------------------- 资质

def test_qualifications_lists_own_with_name_and_days(world):
    expiry = (date.today() + timedelta(days=30)).isoformat()
    _sql(world.db_path,
         "INSERT INTO qualification_defs (id, code, name, category, status, "
         "tenant_id) VALUES (91, 'PMP', '项目管理专业人士', 'certification', "
         "'active', 1)")
    _sql(world.db_path,
         "INSERT INTO qualification_holdings (id, holder_party_id, "
         "qualification_code, level, issue_date, expiry_date, status, "
         "tenant_id) VALUES (92, 101, 'PMP', 'senior', '2024-01-01', ?, "
         "'valid', 1)", (expiry,))
    _sql(world.db_path,
         "INSERT INTO qualification_holdings (id, holder_party_id, "
         "qualification_code, issue_date, status, tenant_id) "
         "VALUES (93, 999, 'PMP', '2024-01-01', 'valid', 1)")

    resp = world.client.get('/api/v1/self/qualifications')
    assert resp.status_code == 200
    items = resp.get_json()['data']['items']
    assert [(item['id'], item['name'], item['days_to_expiry'])
            for item in items] == [(92, '项目管理专业人士', 30)]
    # [HCM P1 T14] 资质表列由 qualification_holding YAML 派生
    columns = resp.get_json()['data']['list_columns']
    assert [col['field'] for col in columns] == [
        'qualification_code', 'level', 'issue_date', 'expiry_date', 'status']


def test_terminated_qualifications_returns_empty(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'terminated', "
         "termination_date = '2026-12-01' WHERE id = 21")

    resp = world.client.get('/api/v1/self/qualifications')
    assert resp.status_code == 200
    assert resp.get_json()['data']['items'] == []


# --------------------------------------------------------------- 读不写

def test_read_endpoints_do_not_change_status(world):
    request_id = _submit(world).get_json()['data']['request_id']
    before = _sql(world.db_path,
                  'SELECT status, updated_at FROM service_requests '
                  'WHERE id = ?', (request_id,))

    world.client.get('/api/v1/self/catalog')
    world.client.get('/api/v1/self/profile')
    world.client.get('/api/v1/self/requests')
    world.client.get('/api/v1/self/requests/%d' % request_id)

    after = _sql(world.db_path,
                 'SELECT status, updated_at FROM service_requests '
                 'WHERE id = ?', (request_id,))
    assert after == before


# --------------------------------------------------------- P1-K5 证据上传

def _upload(world, filename='proof.pdf', content=b'%PDF-1.4 evidence'):
    return world.client.post(
        '/api/v1/self/attachments',
        data={'file': (io.BytesIO(content), filename)},
        content_type='multipart/form-data')


def test_upload_evidence_returns_self_scoped_key(world):
    before_requests = _sql(
        world.db_path, 'SELECT COUNT(*) FROM service_requests')[0][0]
    before_docs = _sql(
        world.db_path, 'SELECT COUNT(*) FROM person_documents')[0][0]

    resp = _upload(world)

    assert resp.status_code == 200
    key = resp.get_json()['data']['storage_key']
    assert re.fullmatch(r'self/1/101/\d{6}/[0-9a-f]{32}\.pdf', key)
    path = Path(os.environ['ATTACHMENT_STORAGE_ROOT']) / key
    assert path.is_file()
    assert path.read_bytes() == b'%PDF-1.4 evidence'
    # 仅传输：不产生业务行
    assert _sql(
        world.db_path, 'SELECT COUNT(*) FROM service_requests')[0][0] == \
        before_requests
    assert _sql(
        world.db_path, 'SELECT COUNT(*) FROM person_documents')[0][0] == \
        before_docs


def test_upload_evidence_allows_terminated_employee(world):
    _sql(world.db_path,
         "UPDATE employees SET status = 'terminated', "
         "termination_date = '2026-12-01' WHERE id = 21")

    resp = _upload(world, filename='proof.png', content=b'\x89PNG\r\n')

    assert resp.status_code == 200
    assert resp.get_json()['data']['storage_key'].endswith('.png')


def test_upload_evidence_rejects_disallowed_extension(world):
    resp = _upload(world, filename='proof.exe', content=b'MZ')

    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'SELF_FILE_TYPE'


def test_upload_evidence_rejects_missing_file(world):
    resp = world.client.post('/api/v1/self/attachments', data={})

    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'SELF_FILE_REQUIRED'


def test_upload_evidence_rejects_oversize(world):
    too_big = b'x' * (10 * 1024 * 1024 + 1)
    resp = _upload(world, content=too_big)

    assert resp.status_code == 413
    assert resp.get_json()['code'] == 'SELF_FILE_TOO_LARGE'
    root = Path(os.environ['ATTACHMENT_STORAGE_ROOT'])
    assert not list(root.rglob('*.part'))
# --------------------------------------------------------- 我的工资条（B6/T5）

def test_payslips_list_only_published_own(world):
    resp = world.client.get('/api/v1/self/payslips')

    assert resp.status_code == 200
    data = resp.get_json()['data']
    # 83 已撤销、84 他人 → 不可见；按 period_start DESC, id DESC
    assert data['total'] == 2
    assert [item['id'] for item in data['items']] == [81, 82]
    first = data['items'][0]
    assert first['period_code'] == 'PC-2026-11'
    assert first['net_amount'] == 8000
    # status 恒 PUBLISHED 不下发；employee_id 不外泄
    assert 'status' not in first
    assert 'employee_id' not in first
    fields = [col['field'] for col in data['list_columns']]
    assert 'period_code' in fields and 'net_amount' in fields
    assert 'status' not in fields and 'employee_id' not in fields


def test_payslips_list_limit_applies(world):
    resp = world.client.get('/api/v1/self/payslips?limit=1')

    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert [item['id'] for item in data['items']] == [81]
    assert data['total'] == 2


def test_payslip_detail_groups_and_facets(world):
    resp = world.client.get('/api/v1/self/payslips/81')

    assert resp.status_code == 200
    data = resp.get_json()['data']
    payslip = data['payslip']
    assert payslip['period_code'] == 'PC-2026-11'
    assert payslip['gross_amount'] == 10000
    assert payslip['deduction_amount'] == 2000
    assert payslip['net_amount'] == 8000
    assert payslip['published_at']
    # 身份与批次不外泄
    assert 'employee_id' not in payslip and 'batch_id' not in payslip

    groups = data['groups']
    assert [line['item_name'] for line in groups['earnings']] == ['基本工资']
    assert [line['item_name'] for line in groups['deductions']] == ['个人所得税']
    assert [line['item_name'] for line in groups['employer_costs']] == ['养老（单位）']
    # STATISTIC 不进工资条
    all_names = [line['item_name'] for lines in groups.values() for line in lines]
    assert '人数统计' not in all_names
    # 行字段契约固定四项
    assert set(groups['earnings'][0]) == {'item_name', 'quantity', 'unit', 'amount'}
    assert data['detail_facets']
    assert 'amount' in [col['field'] for col in data['line_columns']]


@pytest.mark.parametrize('payslip_id', [83, 84, 9999])
def test_payslip_detail_hidden_returns_404(world, payslip_id):
    resp = world.client.get('/api/v1/self/payslips/%s' % payslip_id)

    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'PAYSLIP_NOT_FOUND'


def test_payslip_pdf_download(world, monkeypatch):
    calls = []

    def fake_print(bo_code, type_code, doc_id, **kwargs):
        calls.append((bo_code, type_code, doc_id, kwargs.get('trigger')))
        return {'pdf': b'%PDF-1.4 payslip'}

    monkeypatch.setattr('meta.services.print_service.print_document', fake_print)
    resp = world.client.get('/api/v1/self/payslips/81/pdf')

    assert resp.status_code == 200
    assert resp.mimetype == 'application/pdf'
    assert 'attachment' in resp.headers['Content-Disposition']
    assert resp.data == b'%PDF-1.4 payslip'
    assert calls == [('payslip', 'payslip', '81', 'download')]


def test_payslip_pdf_checks_ownership_before_render(world, monkeypatch):
    def fake_print(*args, **kwargs):
        raise AssertionError('他人工资条不应进入渲染')

    monkeypatch.setattr('meta.services.print_service.print_document', fake_print)
    resp = world.client.get('/api/v1/self/payslips/84/pdf')

    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'PAYSLIP_NOT_FOUND'


def test_payslip_pdf_failure_returns_payslip_pdf_failed(world, monkeypatch):
    def fake_print(*args, **kwargs):
        raise RuntimeError('chromium crashed')

    monkeypatch.setattr('meta.services.print_service.print_document', fake_print)
    resp = world.client.get('/api/v1/self/payslips/81/pdf')

    assert resp.status_code == 500
    assert resp.get_json()['code'] == 'PAYSLIP_PDF_FAILED'
