# -*- coding: utf-8 -*-
"""
[正例] 断言契约：状态码 + 字段回读 + 失败路径，三条都落在真实副作用上。

对应检查（写反例会命中右侧 lint code）：
- 只断 2xx 不断字段              -> status-only-assert (medium)
- return 当断言                  -> assert-return-only (medium)
- skip 无 reason                 -> skip-without-reason (medium)
- 数据量过大                     -> data-volume-fixture (high)

本文件扩展名 .tpl，pytest 与 lint 都不收集，照抄后改名为 test_<行为>.py。
"""
import uuid

import pytest

from meta.tests.shared.assertions import assert_created_roundtrip, assert_status, get_items

pytestmark = [pytest.mark.integration]


def test_create_read_back_fields(api_client, admin_headers):
    """正向：201 + 回读详情逐字段比对（不是只看创建响应）。"""
    code = f'dom_{uuid.uuid4().hex[:8]}'
    payload = {'code': code, 'name': '契约示例'}
    _, obj_id, detail = assert_created_roundtrip(
        api_client, '/api/v2/bo/domain', payload, admin_headers,
        expected={'code': code, 'name': '契约示例'},
    )
    assert detail['id'] == obj_id


def test_create_missing_required_field_rejected(api_client, admin_headers):
    """失败路径：缺必填字段必须 400，且错误码可定位（不是泛泛的 5xx）。"""
    resp = api_client.post('/api/v2/bo/domain', json={'name': '缺 code'}, headers=admin_headers)
    assert_status(resp, [400])
    body = resp.get_json()
    assert body.get('error_code'), f'400 响应缺 error_code: {body}'


def test_unique_code_conflict(api_client, admin_headers):
    """失败路径：业务键冲突必须 409/400，且库里仍只有一条。"""
    code = f'dom_{uuid.uuid4().hex[:8]}'
    _, _, _ = assert_created_roundtrip(
        api_client, '/api/v2/bo/domain', {'code': code, 'name': '第一条'}, admin_headers)

    resp = api_client.post(
        '/api/v2/bo/domain', json={'code': code, 'name': '重复'}, headers=admin_headers)
    assert_status(resp, [400, 409])

    listed = api_client.get(
        f'/api/v2/bo/domain?filters[code]={code}', headers=admin_headers)
    assert_status(listed, [200])
    assert len(get_items(listed)) == 1, f'重复 code 落库了两条: {code}'