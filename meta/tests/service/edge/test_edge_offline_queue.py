# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批226 双后端化：OfflineQueue 直连 SQLite 文件，PG 下 fixture 显式 skip
"""FR-012 边缘离线队列测试。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md §FR-012

覆盖：
- 幂等键 ``task_id + client_token``：重复入队不新增；
- 按入队顺序取出与重放；
- 重放成功标记 replayed，二次重放不再提交；
- 提交成功但本地未确认（模拟崩溃）后重放：服务端按 token 幂等，记账仍 1 条；
- 冲突标记 conflict 并记录错误，默认停止以保持顺序，可回调转异常单。
"""
import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.edge.offline_queue import (  # noqa: E402
    STATUS_CONFLICT,
    STATUS_PENDING,
    STATUS_REPLAYED,
    OfflineQueue,
)

pytestmark = pytest.mark.unit


@pytest.fixture()
def queue(tmp_path):
    """队列库放在不存在的子目录，验证目录自动创建。"""
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='批226: OfflineQueue 直连 SQLite 文件，仅 SQLite 后端可跑')
    return OfflineQueue(str(tmp_path / 'edge' / 'offline_queue.db'))


def _ok_recorder(calls):
    def submit(task_id, payload, client_token):
        calls.append((task_id, payload, client_token))
    return submit


# ── 入队幂等 ──────────────────────────────────────────────
def test_enqueue_dedupes_by_task_and_token(queue):
    first = queue.enqueue(101, 'tok-a', {'qty': 1})
    second = queue.enqueue(101, 'tok-a', {'qty': 1})
    assert first['duplicate'] is False
    assert second['duplicate'] is True
    assert first['id'] == second['id']
    assert queue.stats()[STATUS_PENDING] == 1


def test_same_token_different_task_creates_new_item(queue):
    queue.enqueue(101, 'tok-a')
    item = queue.enqueue(102, 'tok-a')
    assert item['duplicate'] is False
    assert queue.stats()[STATUS_PENDING] == 2


def test_missing_task_or_token_rejected(queue):
    with pytest.raises(ValueError):
        queue.enqueue(None, 'tok-a')
    with pytest.raises(ValueError):
        queue.enqueue(1, '   ')


def test_pending_preserves_enqueue_order(queue):
    for task_id in (203, 201, 202):
        queue.enqueue(task_id, 'tok-%s' % task_id)
    assert [item['task_id'] for item in queue.pending()] == [203, 201, 202]


# ── 重放 ─────────────────────────────────────────────────
def test_replay_in_order_and_marks_replayed(queue):
    calls = []
    for task_id in (11, 12):
        queue.enqueue(task_id, 'tok-%s' % task_id, {'line': task_id})

    result = queue.replay(_ok_recorder(calls))

    assert calls == [(11, {'line': 11}, 'tok-11'),
                     (12, {'line': 12}, 'tok-12')]
    assert result['replayed'] == 2
    assert result['conflicts'] == 0
    assert result['pending'] == 0
    assert queue.stats()[STATUS_REPLAYED] == 2


def test_replay_twice_does_not_repost(queue):
    calls = []
    queue.enqueue(1, 'tok')
    queue.replay(_ok_recorder(calls))
    second = queue.replay(_ok_recorder(calls))
    assert calls == [(1, {}, 'tok')]
    assert second['attempted'] == 0
    assert queue.stats()[STATUS_REPLAYED] == 1


def test_crash_before_ack_replays_without_double_posting(queue):
    """提交成功但本地未 mark（模拟进程中断）→ 再次重放仍提交；
    作业服务按 ``client_token`` 幂等（``_event_posted``），记账保持 1 条。
    """
    ledger = set()

    def submit(task_id, payload, client_token):
        # 模拟 work_execution_service._event_posted 的幂等语义
        ledger.add((task_id, client_token))

    queue.enqueue(7, 'tok-7')
    item = queue.pending()[0]
    submit(item['task_id'], item['payload'], item['client_token'])  # 成功但未确认

    result = queue.replay(submit)

    assert result['replayed'] == 1
    assert len(ledger) == 1
    assert queue.stats()[STATUS_REPLAYED] == 1


def test_payload_round_trips(queue):
    queue.enqueue(5, 'tok-5', {'qty': 3, 'note': '待确认'})
    payload = queue.pending()[0]['payload']
    assert payload == {'qty': 3, 'note': '待确认'}


# ── 冲突 ─────────────────────────────────────────────────
def test_conflict_stops_and_records_error(queue):
    queue.enqueue(1, 'tok-1')
    queue.enqueue(2, 'tok-2')

    def submit(task_id, payload, client_token):
        if task_id == 1:
            raise RuntimeError('TASK_STATUS_INVALID')

    result = queue.replay(submit)

    assert result['replayed'] == 0
    assert result['conflicts'] == 1
    assert result['stopped_on_conflict'] is True
    assert result['conflict_items'][0]['client_token'] == 'tok-1'
    stats = queue.stats()
    assert stats[STATUS_CONFLICT] == 1
    assert stats[STATUS_PENDING] == 1


def test_conflict_can_continue_when_configured(queue):
    queue.enqueue(1, 'tok-1')
    queue.enqueue(2, 'tok-2')

    def submit(task_id, payload, client_token):
        if task_id == 1:
            raise ValueError('conflict')

    result = queue.replay(submit, stop_on_conflict=False)

    assert result['conflicts'] == 1
    assert result['replayed'] == 1
    assert result['pending'] == 0


def test_on_conflict_callback_receives_item_and_exception(queue):
    seen = []
    queue.enqueue(9, 'tok-9')

    def submit(task_id, payload, client_token):
        raise ValueError('冲突内容')

    queue.replay(submit, on_conflict=lambda item, exc: seen.append(
        (item['client_token'], str(exc))))

    assert seen == [('tok-9', '冲突内容')]

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
