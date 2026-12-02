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