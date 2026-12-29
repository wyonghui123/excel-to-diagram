# -*- coding: utf-8 -*-
"""
GAP-012: db_admin_api 端到端测试 (6 用例)

[NEW] 2026-06-07 批次: 补齐 db_admin_api (3 端点) 的端到端测试
- GET  /api/v2/action/_db_health
- POST /api/v2/action/db.backup
- POST /api/v2/action/db.recover (含 dry_run 路径)
"""
import json
import pytest

pytestmark = pytest.mark.integration


class TestDBAdminAPI:
    """db_admin_api 端到端测试 (GAP-012)"""

    def test_db_health_admin(self, api_client, admin_headers):
        """GET /_db_health admin → 健康检查"""
        resp = api_client.get('/api/v2/action/_db_health', headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        data = body['data']
        # 核心字段
        for key in ('pool_stats', 'write_queue_stats', 'integrity', 'db_size', 'status', 'checked_at'):
            assert key in data

    def test_db_health_requires_admin(self, api_client, regular_user_headers):
        """GET /_db_health 非 admin → 403"""
        resp = api_client.get('/api/v2/action/_db_health', headers=regular_user_headers)
        assert resp.status_code == 403
        body = resp.get_json()
        assert body.get('success') is False

    def test_db_backup_creates_file(self, api_client, admin_headers):
        """POST /db.backup 立即备份（不支持该能力的后端显式 501）"""
        from meta.tests.test_db_support import current_maintenance_capabilities
        resp = api_client.post('/api/v2/action/db.backup', json={}, headers=admin_headers)
        if not current_maintenance_capabilities().get('backup'):
            assert resp.status_code == 501, resp.get_data(as_text=True)
            assert (resp.get_json() or {}).get('message')
            return
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        data = body['data']
        # 备份文件信息
        assert 'filename' in data
        assert 'size' in data
        assert 'duration_ms' in data
        assert 'integrity' in data
        assert data['integrity'] == 'ok'

    def test_db_backup_requires_admin(self, api_client, regular_user_headers):
        """POST /db.backup 非 admin → 403"""
        resp = api_client.post('/api/v2/action/db.backup', json={}, headers=regular_user_headers)
        assert resp.status_code == 403

    def test_db_recover_missing_filename_400(self, api_client, admin_headers):
        """POST /db.recover 缺 backup_filename → 400"""
        resp = api_client.post('/api/v2/action/db.recover', json={}, headers=admin_headers)
        assert resp.status_code == 400
        body = resp.get_json()
        assert body.get('success') is False
        assert 'backup_filename' in body.get('message', '')

    def test_db_recover_dry_run(self, api_client, admin_headers):
        """POST /db.recover?dry_run=true 不实际恢复（不支持该能力的后端显式 501）"""
        from meta.tests.test_db_support import current_maintenance_capabilities
        if not current_maintenance_capabilities().get('recover'):
            resp = api_client.post(
                '/api/v2/action/db.recover',
                json={'backup_filename': 'dummy.db', 'dry_run': True},
                headers=admin_headers,
            )
            assert resp.status_code == 501, resp.get_data(as_text=True)
            return
        # 先创建一个备份
        backup_resp = api_client.post('/api/v2/action/db.backup', json={}, headers=admin_headers)
        if backup_resp.status_code != 200:
            pytest.skip("Cannot create backup for test")
        backup_filename = backup_resp.get_json()['data']['filename']
        # dry run
        resp = api_client.post(
            '/api/v2/action/db.recover',
            json={'backup_filename': backup_filename, 'dry_run': True},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        data = body['data']
        assert data['dry_run'] is True
        assert data['integrity'] == 'ok'

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
