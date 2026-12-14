# -*- coding: utf-8 -*-
"""QueryPlanCache（v2 查询计划缓存）契约测试。

该模块此前覆盖率为 0%：它只在 ``unified_query_facade`` 的 v2 分支里被延迟导入，
单测从未走到。这里直接锁住缓存语义（命中 / TTL / LRU / 失效 / 签名稳定性），
避免以后改 TTL 或 LRU 语义时静默退化。
"""
import pytest

from meta.core.query_plan_cache import (
    QueryPlanCache,
    get_query_plan_cache,
    signature_filters,
    signature_ordering,
)

pytestmark = pytest.mark.unit


def test_hit_after_put_and_stats():
    cache = QueryPlanCache(max_size=4, ttl_seconds=60)

    assert cache.get('user', 'a=1') is None
    cache.put('user', 'a=1', '', {'parsed': ['x']})
    assert cache.get('user', 'a=1', '') == {'parsed': ['x']}

    stats = cache.stats()
    assert stats['hits'] == 1
    assert stats['misses'] == 1
    assert stats['size'] == 1
    assert stats['hit_rate'] == '50.00%'
    assert stats['ttl_seconds'] == 60


def test_ttl_expiry_drops_entry():
    cache = QueryPlanCache(ttl_seconds=-1)  # 负 TTL：写后立刻过期
    cache.put('user', 'a=1', '', {'plan': 1})

    assert cache.get('user', 'a=1') is None
    stats = cache.stats()
    assert stats['size'] == 0  # 过期即删除，不占内存
    assert stats['misses'] == 1


def test_lru_eviction_keeps_newest():
    cache = QueryPlanCache(max_size=2)
    cache.put('a', '1', '', {'k': 'a'})
    cache.put('b', '2', '', {'k': 'b'})
    cache.put('c', '3', '', {'k': 'c'})

    assert cache.stats()['evictions'] == 1
    assert cache.get('a', '1') is None  # 最早写入的被淘汰
    assert cache.get('c', '3') == {'k': 'c'}


def test_invalidate_by_entity_and_all():
    cache = QueryPlanCache()
    cache.put('user', '1', '', {'k': 'u'})
    cache.put('order', '2', '', {'k': 'o'})

    cache.invalidate('user')
    assert cache.get('user', '1') is None
    assert cache.get('order', '2') == {'k': 'o'}

    cache.invalidate()
    assert cache.stats()['size'] == 0


def test_signatures_are_stable_and_normalized():
    assert signature_filters({}) == ''
    # 顺序无关：dict 插入顺序不同但签名一致
    assert signature_filters({'b': '2', 'a': '1'}) == signature_filters({'a': '1', 'b': '2'})
    assert signature_filters({'b': '2', 'a': '1'}) == 'a=1|b=2'
    assert signature_ordering('  ID  DESC ') == 'id  desc'
    assert signature_ordering(None) == ''


def test_default_cache_is_singleton():
    assert get_query_plan_cache() is get_query_plan_cache()
