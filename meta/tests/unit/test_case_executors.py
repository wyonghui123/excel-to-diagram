# -*- coding: utf-8 -*-
"""[K3 2026-11-20] Case 执行器注册表单测。

覆盖 spec `spec-platform-case-2026-11-19/spec.md` §6.1 / §6.2：
  · 注册契约（code 一致、重复拒绝、精确类型优先于 `*`）；
  · 未注册动作返回 None（由服务抛 CASE_ACTION_NOT_SUPPORTED）；
  · 4 个内置执行器的返回值形状与 credit_only 的链接副作用。
"""
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

import pytest

pytestmark = pytest.mark.unit

from meta.core.case_kernel.executors import (  # noqa: E402
    CASE_EXECUTOR_DUPLICATE,
    CASE_EXECUTOR_INVALID,
    CASE_EXTERNAL_REF_REQUIRED,
    CaseActionContext,
    CaseActionDef,
    CaseExecutionError,
    clear_registry,
    get_case_action_def,
    get_case_executor,
    is_action_registered,
    register_builtin_executors,
    register_case_executor,
    registered_action_codes,
)


# ─────────────────────────────────────────────────────────────────────────────
# 夹具 / 助手
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _clean_registry():
    # 生产基线 = 内置执行器始终已注册；测试只在其上叠加精确类型注册
    clear_registry()
    register_builtin_executors()
    yield
    clear_registry()
    register_builtin_executors()


class _FakeDataSource:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self


class _DummyExecutor:
    def __init__(self, action_code):
        self.action_code = action_code
        self.validated = 0
        self.executed = 0

    def validate(self, ctx):
        self.validated += 1

    def execute(self, ctx):
        self.executed += 1
        from meta.core.case_kernel.executors import CaseExecutionResult
        return CaseExecutionResult(result={'dummy': True})


def _ctx(action=None, case=None, ds=None, actor='u1'):
    return CaseActionContext(
        data_source=ds or _FakeDataSource(),
        case=case or {'id': 1, 'case_no': 'CASE-1'},
        action=action or {'id': 11, 'case_id': 1},
        line=None,
        case_type=None,
        actor=actor,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 内置动作
# ─────────────────────────────────────────────────────────────────────────────

def test_builtin_definitions_registered():
    register_builtin_executors()
    for code, group in (('accept', 'disposition'), ('credit_only', 'disposition'),
                        ('noop', 'other'), ('effectiveness_verify', 'verification')):
        definition = get_case_action_def('ANY_TYPE', code)
        assert definition is not None
        assert definition.code == code
        assert definition.action_group == group
        assert definition.executor_key == '*:{0}'.format(code)
        assert get_case_executor('ANY_TYPE', code) is not None

    assert set(registered_action_codes()) >= {
        'accept', 'credit_only', 'noop', 'effectiveness_verify'}


def test_unknown_action_returns_none():
    register_builtin_executors()
    assert get_case_action_def('ANY_TYPE', 'scrap') is None
    assert get_case_executor('ANY_TYPE', 'scrap') is None
    assert is_action_registered('scrap') is False
    assert is_action_registered('accept') is True


# ─────────────────────────────────────────────────────────────────────────────
# 注册契约
# ─────────────────────────────────────────────────────────────────────────────

def test_register_exact_type_overrides_wildcard():
    register_builtin_executors()
    executor = _DummyExecutor('noop')
    register_case_executor(
        executor,
        CaseActionDef('noop', '测试空动作', 'other', 'none', 'test:noop'),
        case_type_code='TEST_TYPE')

    assert get_case_action_def('TEST_TYPE', 'noop').executor_key == 'test:noop'
    assert get_case_executor('TEST_TYPE', 'noop') is executor
    # 其他类型仍回落到通配
    assert get_case_action_def('OTHER', 'noop').executor_key == '*:noop'


def test_duplicate_registration_rejected():
    register_builtin_executors()
    executor = _DummyExecutor('accept')
    with pytest.raises(CaseExecutionError) as info:
        register_case_executor(
            executor, CaseActionDef('accept', '接受', 'disposition', 'optional', 'x'))
    assert info.value.code == CASE_EXECUTOR_DUPLICATE


def test_definition_code_must_match_executor():
    executor = _DummyExecutor('foo')
    with pytest.raises(CaseExecutionError) as info:
        register_case_executor(
            executor, CaseActionDef('bar', '不一致', 'other', 'none', 'x'))
    assert info.value.code == CASE_EXECUTOR_INVALID


def test_incomplete_definition_rejected():
    executor = _DummyExecutor('foo')
    with pytest.raises(CaseExecutionError) as info:
        register_case_executor(
            executor, CaseActionDef('foo', '缺执行器键', 'other', 'none', ''))
    assert info.value.code == CASE_EXECUTOR_INVALID


# ─────────────────────────────────────────────────────────────────────────────
# 内置执行器行为
# ─────────────────────────────────────────────────────────────────────────────

def test_accept_executor_returns_executed_without_side_effects():
    executor = get_case_executor('ANY', 'accept')
    executor.validate(_ctx())
    result = executor.execute(_ctx())
    assert result.status == 'executed'
    assert result.side_effects == ()
    assert result.result.get('accepted') is True


def test_noop_and_effectiveness_verify_trace():
    noop_result = get_case_executor('ANY', 'noop').execute(_ctx(actor='tester'))
    assert noop_result.status == 'executed'
    assert noop_result.result.get('noop') is True

    verify_result = get_case_executor('ANY', 'effectiveness_verify').execute(
        _ctx(actor='tester'))
    assert verify_result.result == {'verified': True, 'verified_by': 'tester'}


def test_credit_only_requires_external_ref():
    executor = get_case_executor('ANY', 'credit_only')
    with pytest.raises(CaseExecutionError) as info:
        executor.validate(_ctx(action={'id': 11, 'case_id': 1}))
    assert info.value.code == CASE_EXTERNAL_REF_REQUIRED


def test_credit_only_writes_finance_link():
    ds = _FakeDataSource()
    executor = get_case_executor('ANY', 'credit_only')
    ctx = _ctx(action={'id': 11, 'case_id': 7, 'external_ref': 'CN-2026-0001'},
               ds=ds)
    executor.validate(ctx)
    result = executor.execute(ctx)

    assert result.status == 'executed'
    assert result.external_ref == 'CN-2026-0001'
    assert result.side_effects == ()
    sql, params = ds.calls[0]
    assert 'INSERT OR IGNORE INTO case_links' in sql
    assert "relation, object_type, object_id" in sql
    assert "'finance_document'" in sql
    assert params[0] == 7
    assert params[1] == 'CN-2026-0001'
