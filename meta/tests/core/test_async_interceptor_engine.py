# -*- coding: utf-8 -*-
"""异步拦截器执行引擎场景：按事务语义分四组，组内按依赖顺序执行。

业务场景（对齐 BO 框架的 before/after/error 三阶段）：

  S1 分组：只读并行 / 读写串行 / 写串行 / 提交后异步，未登记类型默认读写组
  S2 before 顺序：只读(并行) → 读写 → 写
  S3 after 顺序：写(逆序) → 读写(逆序) → 只读(逆序) → 异步(逆序)
  S4 should_execute=False 的拦截器整条跳过；没有 hook 方法也不报错
  S5 异步组：有审计 writer 时投递，投递被拒则降级同步执行
  S6 error 阶段：逆序回调 on_error，单个拦截器抛错不影响其余
  S7 只读拦截器超时不阻断主流程

该模块此前覆盖率为 0%：只在 BO 框架的函数内延迟导入触达。
"""
import concurrent.futures

import pytest

from meta.core.async_interceptor_engine import AsyncInterceptorEngine

pytestmark = pytest.mark.unit


class _Base:
    def __init__(self, name=None, enabled=True, events=None):
        self.name = name or type(self).__name__
        self._enabled = enabled
        self.events = events if events is not None else []

    def should_execute(self, context):
        return self._enabled

    def before_action(self, context):
        self.events.append(('before', type(self).__name__))

    def after_action(self, context):
        self.events.append(('after', type(self).__name__))


class ContextInterceptor(_Base):
    pass


class AuditInterceptor(_Base):
    pass


class DataPermissionInterceptor(_Base):
    pass


class LockInterceptor(_Base):
    pass


class WeirdInterceptor(_Base):
    pass


class _NoHookInterceptor:
    """既没 before 也没 after 的拦截器：引擎不能因此报错。"""

    name = 'NoHook'


class _Writer:
    def __init__(self, accept=True):
        self.accept = accept
        self.submitted = []

    def submit(self, fn, trace_id=None, transaction_id=None):
        self.submitted.append({'fn': fn, 'trace_id': trace_id})
        return self.accept


class _Ctx:
    trace_id = 'trace-001'


class _TimeoutFuture:
    def result(self, timeout=None):
        raise concurrent.futures.TimeoutError()


class _TimeoutExecutor:
    """所有任务都超时的假线程池，用于稳定复现超时分支。"""

    def __init__(self):
        self.submitted = []

    def submit(self, fn, *args, **kwargs):
        self.submitted.append(fn.__name__)
        return _TimeoutFuture()

    def shutdown(self, wait=True, cancel_futures=False):
        pass


@pytest.fixture
def engine_factory():
    created = []

    def _make(*interceptors, writer=None):
        engine = AsyncInterceptorEngine(list(interceptors), async_audit_writer=writer)
        created.append(engine)
        return engine

    yield _make
    for engine in created:
        engine.shutdown()


# ──────────────────── S1 分组 ────────────────────

def test_interceptors_are_grouped_by_type(engine_factory):
    events = []
    engine = engine_factory(
        ContextInterceptor(events=events),
        AuditInterceptor(events=events),
        DataPermissionInterceptor(events=events),
        LockInterceptor(events=events),
        WeirdInterceptor(events=events),
        _NoHookInterceptor(),
    )

    def names(group):
        return [type(i).__name__ for i in group]

    assert names(engine._pure_readonly) == ['ContextInterceptor']
    assert names(engine._async_group) == ['AuditInterceptor']
    # 未登记的类型默认落读写组，避免被静默丢进"只读并行"里
    assert names(engine._read_modify_write) == [
        'DataPermissionInterceptor', 'WeirdInterceptor', '_NoHookInterceptor']
    assert names(engine._write) == ['LockInterceptor']


# ──────────────────── S2 before 顺序 ────────────────────

def test_execute_before_runs_groups_in_dependency_order(engine_factory):
    events = []
    engine = engine_factory(
        LockInterceptor(events=events),
        DataPermissionInterceptor(events=events),
        ContextInterceptor(events=events),
    )

    engine.execute_before(_Ctx())

    assert [name for _, name in events] == [
        'ContextInterceptor', 'DataPermissionInterceptor', 'LockInterceptor']


# ──────────────────── S3 after 逆序 ────────────────────

def test_execute_after_runs_groups_in_reverse_order(engine_factory):
    events = []
    engine = engine_factory(
        AuditInterceptor(events=events),
        LockInterceptor(events=events),
        DataPermissionInterceptor(events=events),
        ContextInterceptor(events=events),
    )

    engine.execute_after(_Ctx())

    assert [name for _, name in events] == [
        'LockInterceptor', 'DataPermissionInterceptor', 'ContextInterceptor', 'AuditInterceptor']


def test_multiple_interceptors_in_same_group_are_reversed_on_after(engine_factory):
    events = []

    class ComputationInterceptor(_Base):
        pass

    class FormatInterceptor(_Base):
        pass

    # computation / format 都属只读组，after 阶段必须逆序
    engine = engine_factory(ComputationInterceptor(events=events),
                           FormatInterceptor(events=events))

    engine.execute_after(_Ctx())

    assert [name for _, name in events] == ['FormatInterceptor', 'ComputationInterceptor']


# ──────────────────── S4 跳过 / 缺 hook ────────────────────

def test_disabled_interceptor_is_skipped(engine_factory):
    events = []
    engine = engine_factory(
        ContextInterceptor(enabled=False, events=events),
        DataPermissionInterceptor(enabled=False, events=events),
        LockInterceptor(enabled=False, events=events),
    )

    engine.execute_before(_Ctx())
    engine.execute_after(_Ctx())

    assert events == []


def test_interceptor_without_hooks_is_tolerated(engine_factory):
    engine = engine_factory(_NoHookInterceptor())

    engine.execute_before(_Ctx())
    engine.execute_after(_Ctx())  # 不抛异常即通过


# ──────────────────── S5 异步组 ────────────────────

def test_async_group_submits_to_audit_writer(engine_factory):
    events = []
    writer = _Writer()
    engine = engine_factory(AuditInterceptor(events=events), writer=writer)

    engine.execute_after(_Ctx())

    assert len(writer.submitted) == 1
    assert writer.submitted[0]['trace_id'] == 'trace-001'
    assert events == []  # 还没真正执行，交给 writer 调度
    writer.submitted[0]['fn']()
    assert events == [('after', 'AuditInterceptor')]


def test_async_group_falls_back_to_sync_when_rejected(engine_factory):
    events = []
    engine = engine_factory(AuditInterceptor(events=events), writer=_Writer(accept=False))

    engine.execute_after(_Ctx())

    assert events == [('after', 'AuditInterceptor')]


def test_async_group_runs_sync_without_writer(engine_factory):
    events = []
    engine = engine_factory(AuditInterceptor(events=events))

    engine.execute_after(_Ctx())

    assert events == [('after', 'AuditInterceptor')]


# ──────────────────── S6 error 阶段 ────────────────────

def test_execute_error_calls_on_error_in_reverse_and_swallows_failures(engine_factory):
    events = []

    class FirstInterceptor(_Base):
        def on_error(self, context, error):
            events.append(('error', 'first', str(error)))

    class SecondInterceptor(_Base):
        def on_error(self, context, error):
            events.append(('error', 'second', str(error)))
            raise RuntimeError('compensation failed')

    engine = engine_factory(FirstInterceptor(), SecondInterceptor())

    engine.execute_error(_Ctx(), ValueError('boom'))  # 不向外抛

    assert events == [('error', 'second', 'boom'), ('error', 'first', 'boom')]


def test_execute_error_skips_interceptors_without_on_error(engine_factory):
    engine = engine_factory(_NoHookInterceptor())

    engine.execute_error(_Ctx(), ValueError('boom'))  # 不抛异常即通过


# ──────────────────── S7 只读超时 ────────────────────

def test_readonly_timeout_does_not_block_execution(engine_factory):
    events = []
    engine = engine_factory(ContextInterceptor(events=events))
    engine._executor.shutdown(wait=True)
    engine._executor = _TimeoutExecutor()

    engine.execute_before(_Ctx())  # 超时只告警，不向外抛

    assert engine._executor.submitted == ['before_action']
    assert events == []  # 没等到结果，自然不会有事件
