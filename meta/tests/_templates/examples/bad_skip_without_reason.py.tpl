# -*- coding: utf-8 -*-
"""
[反例] skip 无 reason：CI 里只看到一个 S，没人知道缺的是环境、数据还是缺陷。

命中检查：skip-without-reason (medium，由 `--changed --fail-on medium` 阻断)

为什么坏：
- `pytest.skip()` / `@pytest.mark.skip` 不带消息，跑测报告无法归因；
- 环境补齐后也没人知道这条该复活（静音红点长期化）；
- 口径：`pytest.skip("...")` 的**裸字符串常量**才算消息，`f"..."` 不算，
  统一写 `reason=`。

改法（三选一，必须写清「缺什么」）：
- 缺环境：`pytest.skip(reason='3010 后端未启动（本机只有前端）')`
- 缺前提：`pytest.skip(reason='开发库缺 <表>，需先跑迁移 v300')`
- 已知缺陷：`pytest.skip(reason='已知缺陷 #1234：备注删除抛 AttributeError，修复后复活')`

本文件扩展名 .tpl，pytest 与 lint 都不收集。
"""
import pytest


def test_export_consignment_sheet():
    pytest.skip()  # 命中：无 reason


@pytest.mark.skip
def test_import_with_approval_flow():
    assert True  # 命中：装饰器无 reason


@pytest.mark.skipif(True)
def test_release_prep_archive():
    assert True  # 命中：skipif 无 reason