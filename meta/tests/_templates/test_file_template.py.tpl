# -*- coding: utf-8 -*-
"""
[LAYER] integration            # 按层改：unit / service / integration / e2e
[DESCRIPTION] <一句话写清「被测行为」和「为什么值得测」>

新增用例 DoD（四条，缺一条就等于没写）：
1. 真断言——至少一条断言落在副作用/持久化上（回读详情或查 DB）；
   断言里出现 >=500 状态码即视为无效（lint: weak-status-assert）。
2. 幂等可单跑——不依赖执行顺序与残留数据，能 `python d:\filework\test.py --file <本文件>` 单独通过。
3. 耗时可控——本文件 < 20s；数据量取最小必要（禁止 range(1000)/page_size=10000，
   分页、枚举、列级行为与行数无关；lint: data-volume-fixture）。
4. 失败可定位——断言消息带业务键或请求/响应片段；不允许无 reason 的 skip
   （lint: skip-without-reason），也不允许 `return` 当断言（lint: assert-return-only）。

写之前先跑规范检查：
    python scripts/lint_tests.py --fail-on high --baseline meta/tests/lint_baseline.json

用法：复制本文件为 meta/tests/<layer>/test_<行为>.py 后删掉 .tpl 后缀与示例内容。
本文件扩展名为 .tpl，pytest 与 lint 都不会收集它。
"""
import uuid

import pytest

from meta.tests.shared.assertions import (
    assert_created_roundtrip,
    assert_status,
    get_items,
    get_total,
)

# 分层标记必须有：--unit / --integration 车道与 slow 车道靠它筛选
pytestmark = [pytest.mark.integration]


def test_create_then_read_back(api_client, admin_headers):
    """创建 → 断言 201 → 回读详情 → 字段一致（三层断言的最小实现）。"""
    code = f'dom_{uuid.uuid4().hex[:8]}'
    payload = {'code': code, 'name': '示例域'}

    _, obj_id, detail = assert_created_roundtrip(
        api_client, '/api/v2/bo/domain', payload, admin_headers,
        expected={'code': code, 'name': '示例域'},
    )
    assert detail['id'] == obj_id


def test_created_item_visible_in_list(api_client, admin_headers):
    """副作用断言：新建的对象必须出现在列表里（而不是只看创建响应）。"""
    code = f'dom_{uuid.uuid4().hex[:8]}'
    _, obj_id, _ = assert_created_roundtrip(
        api_client, '/api/v2/bo/domain', {'code': code, 'name': '列表校验'},
        admin_headers)

    resp = api_client.get('/api/v2/bo/domain', headers=admin_headers)
    assert_status(resp, [200])
    ids = [item.get('id') for item in get_items(resp)]
    assert obj_id in ids, f'新建 {obj_id} 未出现在列表（total={get_total(resp)}）'