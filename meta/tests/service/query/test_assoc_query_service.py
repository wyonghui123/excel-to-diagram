# -*- coding: utf-8 -*-
"""AssocQueryService 冒烟（M3 v2 路径）。

背景：`AssocQueryService` 当前无生产消费方（`USE_V2_QUERY_ASSOC` 未接线），
一旦接线，最危险的失败模式是「EXISTS 子查询退化为非相关子查询 → 过滤失效，
整表返回」。本用例不落库，用捕获型 facade 锁定三条契约：

  1. 关联查询必须注入**相关**子查询（`target_key = bo.id`），参数为 src_id；
  2. through / target_key 不过 `is_safe_field` 时**不得**注入（防注入）；
  3. facade 抛错时降级为 `{'items': [], 'total': 0, 'error': ...}`，不冒泡。
"""
import pytest

from meta.services.assoc_query_service import (
    AssocQueryService,
    get_assoc_query_service,
)

pytestmark = pytest.mark.unit


class _FakeResponse:
    items = [{'id': 1, 'name': 'ok'}]
    total = 1
    page = 1
    page_size = 20
    trace_id = 'trace-smoke'


class _CapturingFacade:
    """记录收到的 UnifiedQueryRequest，返回固定响应。"""

    def __init__(self):
        self.requests = []

    def execute(self, req):
        self.requests.append(req)
        return _FakeResponse()


class _BoomFacade:
    def execute(self, req):
        raise RuntimeError('boom')


def _list_associated(svc, **overrides):
    kwargs = dict(
        object_type='user',
        target_entity='role',
        src_id=7,
        through='user_roles',
        source_key='user_id',
        target_key='role_id',
    )
    kwargs.update(overrides)
    return svc.list_associated(**kwargs)


def test_list_associated_injects_correlated_subquery():
    """核心契约：EXISTS 子查询必须与主查询关联（bo.id），且只带 src_id 一个参数。"""
    facade = _CapturingFacade()
    out = _list_associated(AssocQueryService(facade=facade))

    assert out['total'] == 1 and out['items'] == [{'id': 1, 'name': 'ok'}]
    assert len(facade.requests) == 1

    req = facade.requests[0]
    assert req.entity_type == 'role'
    assert len(req.assoc_subqueries) == 1
    subquery = req.assoc_subqueries[0]
    assert subquery['field'] == 'id'
    assert subquery['subquery_params'] == [7]
    sql = subquery['subquery_sql']
    assert 'user_roles' in sql and 'user_id' in sql and 'role_id' in sql
    # 相关子查询特征：必须引用主表别名，否则 EXISTS 对每行恒真
    assert 'bo.id' in sql


@pytest.mark.parametrize('unsafe', [
    {'through': 'user_roles; DROP TABLE x'},
    {'target_key': 'role_id) OR 1=1 --'},
    {'source_key': 'user id'},
])
def test_unsafe_identifier_skips_subquery(unsafe):
    """标识符未过 is_safe_field 时不得把 SQL 拼进去（防注入）。"""
    facade = _CapturingFacade()
    _list_associated(AssocQueryService(facade=facade), **unsafe)
    assert facade.requests[0].assoc_subqueries == []


def test_facade_error_degrades_to_empty_result():
    """执行异常必须降级为空结果 + error 字段，不能冒泡打断调用方。"""
    out = _list_associated(AssocQueryService(facade=_BoomFacade()))
    assert out['items'] == []
    assert out['total'] == 0
    assert 'boom' in out['error']


def test_list_referenced_delegates_to_target_entity_list():
    """引用查询复用 list_associated：不得抛错，且查询打到 target 实体。

    注：引用路径当前未注入过滤（见服务内「已知缺口」注释），接线前需补齐，
    因此这里不对 assoc_subqueries 做断言，避免把缺口固化成契约。
    """
    facade = _CapturingFacade()
    out = AssocQueryService(facade=facade).list_referenced(
        object_type='user', target_entity='role', src_id=7,
        source_key='role_id',
    )
    assert out['total'] == 1
    assert facade.requests[0].entity_type == 'role'


def test_singleton_factory_returns_same_instance():
    assert get_assoc_query_service() is get_assoc_query_service()
