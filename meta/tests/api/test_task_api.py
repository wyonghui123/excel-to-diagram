# -*- coding: utf-8 -*-
"""
GAP-030: task_api (3 端点)

[账本统一 Phase 2c] task-executions retry/cancel 随 Gen1 账本退役一并删除。

[EXPECT] 使用 expect() helper 替代 2 行 (1 行)
"""
import pytest
from meta.tests.shared.assertions import (
    expect, get_json,
)

# 状态码域：未初始化时调度器可能返回 500（已知服务端降级，显式 opt-in）
OK_500 = [200, 500]


class TestTaskAPI:
    def test_status_uninitialized(self, api_client):
        r = expect(api_client, 'get', '/api/v2/task-scheduler/status', OK_500)
        if r.status_code == 500:
            data = get_json(r)
            assert 'not initialized' in data.get('error', '').lower() or 'error' in data

    def test_reload_uninitialized(self, api_client):
        expect(api_client, 'post', '/api/v2/task-scheduler/reload', OK_500)

    def test_queue_stats_uninitialized(self, api_client):
        expect(api_client, 'get', '/api/v2/task-queues/stats', OK_500)


# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
