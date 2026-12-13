# -*- coding: utf-8 -*-
"""
[反例] 只断 2xx、不查字段：写库丢字段 / 单位换算 / 默认值覆盖全都发现不了。

命中检查：status-only-assert (medium，由 `--changed --fail-on medium` 阻断)

为什么坏：
- 200 只证明路由通了，不证明数据落对了；
- 后端若忽略 `name` 直接返回 201，本用例永远绿；
- 复现：把 `create` 实现里的 `name` 写成默认值，本用例仍通过。

改法：照 examples/good_assert_contract.py.tpl，用 `assert_created_roundtrip` 回读比对。

本文件扩展名 .tpl，pytest 与 lint 都不收集。
"""
import uuid

from meta.tests.shared.assertions import assert_status


def test_create_domain(api_client, admin_headers):
    code = f'dom_{uuid.uuid4().hex[:8]}'
    resp = api_client.post(
        '/api/v2/bo/domain', json={'code': code, 'name': '坏例子'}, headers=admin_headers)
    assert_status(resp, [201])  # 到此为止：没有回读，没有字段断言