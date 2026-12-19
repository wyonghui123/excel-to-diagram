# -*- coding: utf-8 -*-
"""返利报表只读 API 测试（权限 / 参数 / 响应契约）。

覆盖 W4 RB-26 新增的 ``/api/v2/rebate/*`` 只读入口：
- 权限拦截（普通用户 403、管理员放行）
- 参数校验（非整数 400）
- 响应契约（``success`` / ``data``）

服务层用桩替换，避免在 API 层重复搭建合同/发票夹具；
报表口径本身的正确性由 ``test_rebate_report_service.py`` 覆盖。
"""

import pytest

from meta.api import rebate_api as api_module

pytestmark = pytest.mark.integration

VOLUME_URL = '/api/v2/rebate/volume-report'
DRILLDOWN_URL = '/api/v2/rebate/volume-drilldown'
PERIOD = '?contract_id=1&period_from=2026-01-01&period_to=2026-01-31'


class _StubReportService:
    """记录调用参数并返回最小结构，供路由/契约断言。"""

    def __init__(self):
        self.calls = []

    def volume_report(self, **kwargs):
        self.calls.append(('volume_report', kwargs))
        return {'contract_id': kwargs.get('contract_id'),
                'total_value': 100.0, 'fact_count': 0, 'rows': []}

    def volume_drilldown(self, snapshot_id=None, item_id=None):
        self.calls.append(('volume_drilldown', snapshot_id, item_id))
        return [{'line_id': 1, 'qty': 2.0}]

    def accrual_report(self, contract_id=None, period_from=None,
                       period_to=None):
        self.calls.append(('accrual_report', contract_id))
        return {'contract_id': contract_id, 'balance': 10.0, 'entries': []}

    def settlement_report(self, contract_id=None, status=None):
        self.calls.append(('settlement_report', contract_id, status))
        return {'total_net': 10.0, 'settlements': []}

    def settlement_drilldown(self, settlement_id):
        self.calls.append(('settlement_drilldown', settlement_id))
        return {'settlement_id': settlement_id, 'lines': [], 'replay': None}

    def replay_settlement(self, settlement_id):
        self.calls.append(('replay_settlement', settlement_id))
        return {'settlement_id': settlement_id, 'matches': True}


@pytest.fixture
def stub_service():
    stub = _StubReportService()
    api_module._service = stub
    yield stub
    api_module._service = None


def test_volume_report_requires_permission(api_client, regular_user_headers,
                                           stub_service):
    resp = api_client.get(VOLUME_URL + PERIOD, headers=regular_user_headers)

    assert resp.status_code == 403
    assert stub_service.calls == []


def test_volume_report_returns_data(api_client, admin_headers, stub_service):
    resp = api_client.get(VOLUME_URL + PERIOD, headers=admin_headers)

    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['total_value'] == 100.0
    assert stub_service.calls[0][1]['contract_id'] == 1


def test_volume_report_rejects_non_integer(api_client, admin_headers,
                                           stub_service):
    resp = api_client.get(
        VOLUME_URL + '?contract_id=abc&period_from=2026-01-01&period_to=2026-01-31',
        headers=admin_headers)

    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'INVALID_ARGUMENT'
    assert stub_service.calls == []


def test_volume_drilldown_returns_rows(api_client, admin_headers, stub_service):
    resp = api_client.get(DRILLDOWN_URL + '?snapshot_id=7&item_id=3',
                          headers=admin_headers)

    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['total'] == 1
    assert data['rows'][0]['line_id'] == 1
    assert stub_service.calls[0] == ('volume_drilldown', 7, 3)


def test_accrual_report_returns_balance(api_client, admin_headers,
                                        stub_service):
    resp = api_client.get(
        '/api/v2/rebate/accrual-report?contract_id=2&period_from=2026-01-01'
        '&period_to=2026-01-31', headers=admin_headers)

    assert resp.status_code == 200
    assert resp.get_json()['data']['balance'] == 10.0
    assert stub_service.calls[0] == ('accrual_report', 2)


def test_settlement_report_lists_settlements(api_client, admin_headers,
                                             stub_service):
    resp = api_client.get('/api/v2/rebate/settlement-report?contract_id=2&status=posted',
                          headers=admin_headers)

    assert resp.status_code == 200
    assert resp.get_json()['data']['total_net'] == 10.0
    assert stub_service.calls[0] == ('settlement_report', 2, 'posted')


def test_settlement_detail_and_replay(api_client, admin_headers,
                                      stub_service):
    detail = api_client.get('/api/v2/rebate/settlements/5', headers=admin_headers)
    replay = api_client.get('/api/v2/rebate/settlements/5/replay',
                            headers=admin_headers)

    assert detail.status_code == 200
    assert detail.get_json()['data']['settlement_id'] == 5
    assert replay.status_code == 200
    assert replay.get_json()['data']['matches'] is True
    assert stub_service.calls == [('settlement_drilldown', 5),
                                  ('replay_settlement', 5)]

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
