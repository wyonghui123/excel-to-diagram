# -*- coding: utf-8 -*-
"""技能与能力 API 契约测试（/api/v1/skills/* 与 /api/v1/self/skills*）。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §8 / §11
覆盖: 自助申报 → 证据 → 提交核验 → 管理端接受/核验；权限 403；差距；
      错误码（重复/锁定/未提供证据）。
"""
# ALLOW_RAW_SQL: 本测试用隔离临时库建最小表并直接造数。

import os
import sqlite3
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from flask import Flask

from meta.api import self_service_api
from meta.api.self_service_api import init_self_service_api, self_service_bp
from meta.api.skill_api import init_skill_api, skill_bp
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import auth_middleware as auth_mw
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

DEFAULT_USER = {'user_id': 1, 'username': 'zhangsan', 'display_name': '张三'}

TABLES = [
    'users', 'person_profiles', 'employees', 'assignment', 'projects',
    'skills', 'person_skills', 'skill_requirements',
    'person_skill_evidences', 'skill_proficiency_levels',
]


class _FakeTokenService:
    user = dict(DEFAULT_USER)
    permissions = ['skill:read', 'skill:verify', 'skill:manage']

    @classmethod
    def verify_token(cls, token):
        payload = dict(cls.user)
        payload['permissions'] = list(cls.permissions)
        return payload


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    _FakeTokenService.user = dict(DEFAULT_USER)
    _FakeTokenService.permissions = ['skill:read', 'skill:verify',
                                     'skill:manage']
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setenv('APP_ENV', 'test')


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
        "INSERT INTO skills (id, code, name, category, skill_type, status, "
        "requires_certification, default_validity_months, tenant_id) "
        "VALUES (1, 'WELD', '焊接', 'trade', 'specialist', 'active', 1, 12, 1)")
    conn.execute(
        "INSERT INTO skill_requirements (id, skill_id, scope_type, scope_id, "
        "min_level, is_mandatory, is_require_valid, is_critical, "
        "effective_start_date, tenant_id) VALUES (1, 1, 'org', 7, 3, 1, 1, "
        "1, '2020-01-01', 1)")
    conn.commit()


@pytest.fixture()
def world(tmp_path, monkeypatch):
    db_path = tmp_path / 'skill_api.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, TABLES)
        _seed(conn)
    finally:
        conn.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    adapter.execute('PRAGMA foreign_keys=OFF')
    app = Flask(__name__)
    app.config['TESTING'] = True
    init_self_service_api(adapter)
    init_skill_api(adapter)
    app.register_blueprint(self_service_bp)
    app.register_blueprint(skill_bp)
    yield SimpleNamespace(client=app.test_client(), ds=adapter,
                          db_path=str(db_path))
    adapter.disconnect()


def test_self_declare_evidence_submit_and_admin_verify(world):
    client = world.client
    # 申报技能（未填到期日 → 按默认有效期 12 个月计算）
    resp = client.post('/api/v1/self/skills', json={
        'skill_id': 1, 'level': 2, 'acquired_date': '2026-01-01'})
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()['data']
    assert data['status'] == 'unverified'
    assert data['expiry_date'] == '2027-01-01'
    ps_id = data['person_skill_id']

    # 未提供证据不可提交核验
    resp = client.post(f'/api/v1/self/skills/{ps_id}/submit')
    assert resp.status_code == 422
    assert resp.get_json()['code'] == 'person_skill_evidence_required'

    # 提交证据
    resp = client.post(f'/api/v1/self/skills/{ps_id}/evidences', json={
        'evidence_type': 'certificate', 'title': '焊工证',
        'evidence_date': '2026-02-01', 'evidence_level': 4})
    assert resp.status_code == 200, resp.get_json()
    evidence_id = resp.get_json()['data']['evidence_id']

    # 提交核验
    resp = client.post(f'/api/v1/self/skills/{ps_id}/submit')
    assert resp.status_code == 200
    assert resp.get_json()['data']['verification_status'] == 'pending'

    # 待核验锁定修改 → 409
    resp = client.patch(f'/api/v1/self/skills/{ps_id}',
                        json={'level': 3})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'person_skill_locked'

    # 核验队列
    resp = client.get('/api/v1/skills/verifications?status=pending')
    assert resp.status_code == 200
    items = resp.get_json()['data']['items']
    assert len(items) == 1
    assert items[0]['skill_code'] == 'WELD'
    assert len(items[0]['evidences']) == 1

    # 接受证据 → 等级重算
    resp = client.post(f'/api/v1/skills/evidences/{evidence_id}/accept',
                       json={})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['data']['level'] == 4
    assert resp.get_json()['data']['level_source'] == 'evidence_computed'
    # 重复接受 → 409
    resp = client.post(f'/api/v1/skills/evidences/{evidence_id}/accept',
                       json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'skill_evidence_not_pending'

    # 核验通过
    resp = client.post(f'/api/v1/skills/person-skills/{ps_id}/verify',
                       json={'verification_source': 'hr'})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['data']['verification_status'] == 'verified'
    assert resp.get_json()['data']['level'] == 4

    # 我的技能列表（含置信度与等级描述）
    resp = client.get('/api/v1/self/skills')
    assert resp.status_code == 200
    my = resp.get_json()['data']['items']
    assert len(my) == 1
    assert my[0]['verification_status'] == 'verified'
    assert my[0]['confidence'] == 1.0
    assert my[0]['level_description']['level'] == 4

    # 差距：org 7 要求 3 级 → 已达标
    resp = client.get('/api/v1/self/skills/gaps')
    assert resp.status_code == 200
    gaps = resp.get_json()['data']
    assert gaps['summary']['met'] == 1
    assert gaps['items'][0]['status'] == 'met'

    # 批量刷新状态
    resp = client.post('/api/v1/skills/refresh-status', json={})
    assert resp.status_code == 200
    assert resp.get_json()['data']['scanned'] >= 1


def test_admin_adjust_level_and_reject_flow(world):
    client = world.client
    ps_id = client.post('/api/v1/self/skills', json={
        'skill_id': 1, 'level': 2, 'acquired_date': '2026-01-01'}
    ).get_json()['data']['person_skill_id']
    evidence_id = client.post(
        f'/api/v1/self/skills/{ps_id}/evidences', json={
            'evidence_type': 'course', 'title': '焊接课程',
            'evidence_date': '2026-02-01', 'evidence_level': 3}
    ).get_json()['data']['evidence_id']
    client.post(f'/api/v1/self/skills/{ps_id}/submit')

    # 人工调级缺少原因 → 422
    resp = client.post(
        f'/api/v1/skills/person-skills/{ps_id}/adjust-level',
        json={'level': 5, 'reason': ''})
    assert resp.status_code == 422
    assert resp.get_json()['code'] == 'skill_adjust_reason_required'
    resp = client.post(
        f'/api/v1/skills/person-skills/{ps_id}/adjust-level',
        json={'level': 5, 'reason': '主管评估'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['level'] == 5
    assert resp.get_json()['data']['level_source'] == 'hr_adjusted'

    # 证据驳回 → 核验驳回
    resp = client.post(f'/api/v1/skills/evidences/{evidence_id}/reject',
                       json={'reason': ''})
    assert resp.status_code == 422
    resp = client.post(f'/api/v1/skills/evidences/{evidence_id}/reject',
                       json={'reason': '材料不全'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['status'] == 'rejected'
    resp = client.post(f'/api/v1/skills/person-skills/{ps_id}/reject',
                       json={'reason': '证据不足'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['verification_status'] == 'failed'


def test_permission_denied_without_verify_permission(world):
    _FakeTokenService.permissions = ['skill:read']
    resp = world.client.get('/api/v1/skills/verifications')
    assert resp.status_code == 403
    resp = world.client.post('/api/v1/skills/refresh-status', json={})
    assert resp.status_code == 403


def test_self_skill_withdraw_and_duplicate_error(world):
    client = world.client
    payload = {'skill_id': 1, 'level': 2, 'acquired_date': '2026-01-01'}
    ps_id = client.post('/api/v1/self/skills', json=payload).get_json()[
        'data']['person_skill_id']
    # 同取得日重复申报 → 409
    resp = client.post('/api/v1/self/skills', json=payload)
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'person_skill_duplicate'
    # 无证据可撤回
    resp = client.delete(f'/api/v1/self/skills/{ps_id}')
    assert resp.status_code == 200
    assert resp.get_json()['data']['deleted'] is True
    assert client.get('/api/v1/self/skills').get_json()['data']['items'] == []
    # 技能选项搜索
    resp = client.get('/api/v1/self/skills/options?keyword=WELD')
    assert resp.status_code == 200
    assert resp.get_json()['data']['items'][0]['code'] == 'WELD'


# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
