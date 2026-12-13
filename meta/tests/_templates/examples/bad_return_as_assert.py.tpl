# -*- coding: utf-8 -*-
"""
[反例] return 当断言：pytest 丢弃 `test_*` 的返回值，等于这条用例什么都没验。

命中检查：assert-return-only (medium，由 `--changed --fail-on medium` 阻断)

为什么坏：
- `return resp.status_code == 200` 不做任何断言，失败也绿；
- `return False` 只是普通函数写法，pytest 不会当失败；
- 常见来源：把 `main()` 风格脚本直接搬进 `test_*.py`。

改法：`assert` 显式表达，消息里带业务键或响应片段。

本文件扩展名 .tpl，pytest 与 lint 都不收集。
"""
from meta.tests.shared.assertions import assert_status


def test_delete_domain(api_client, admin_headers, created_domain):
    resp = api_client.delete(
        f"/api/v2/bo/domain/{created_domain['id']}", headers=admin_headers)
    return resp.status_code == 200  # 命中：返回值被丢弃，等于没断言


def test_domain_list_shape(api_client, admin_headers):
    resp = api_client.get('/api/v2/bo/domain', headers=admin_headers)
    assert_status(resp, [200])
    return len(resp.get_json().get('data', [])) > 0  # 命中：同样被丢弃