# -*- coding: utf-8 -*-
"""迁移 CLI 测试（M4-02）。

覆盖:
  · plan 成功退出 0 且输出 plan_hash + steps；
  · 非法 kind / mode 退出 2；
  · apply 缺 plan_hash 退出 1 且错误码 PLAN_STALE；
  · verify 的 `mismatch_policy='warn'` 退出 0 且输出 warning。

直接调用 `main([...])` 并注入内存数据源 / 注册表，避免触碰平台库。
"""

import contextlib
import io
import json
import sqlite3

import pytest

from meta.core.job_run_store import JobRunStore
from meta.core.migration import errors
from meta.core.migration.protocol import VerificationReport
from meta.core.migration.registry import AdapterRegistry
from meta.migrations import v246__background_job_infrastructure as v246
from meta.migrations import v293__migration_profiles as v293
from meta.tests import inventory_test_doubles as inv
from meta.tests.service.test_migration_kernel import _FakeAdapter
from meta.tools import migration as cli

pytestmark = pytest.mark.unit


class _SchemaFake(_FakeAdapter):
    """CLI 只接受 schema/config/data，故把内核测试用的假适配器映射为 schema。"""

    kind = 'schema'


@pytest.fixture()
def env():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    v246._do_tables(conn)
    v246._do_indexes(conn)
    v246._do_job_definitions(conn)
    v246._do_triggers(conn)
    conn.execute('ALTER TABLE task_runs ADD COLUMN tenant_id INTEGER '
                 'NOT NULL DEFAULT 1')
    v293._do_job_definition(conn)

    ds = inv.MemDS(conn)
    store = JobRunStore(ds)
    adapter = _SchemaFake()
    registry = AdapterRegistry()
    registry.register(adapter)
    try:
        yield ds, store, registry, adapter
    finally:
        conn.close()


def _invoke(env, argv):
    """执行 CLI，返回 (退出码, stdout, stderr)；显式重定向以避免捕获差异。"""
    ds, store, registry, _adapter = env
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, data_source=ds, store=store, registry=registry)
    return code, out.getvalue(), err.getvalue()


def _json_tail(text):
    """忽略审计噪声（MemDS 不支持 insert 时会打印提示），从首个 `{` 解析摘要。"""
    index = text.find('{')
    assert index >= 0, 'no JSON summary in stdout: %r' % text[:500]
    return json.loads(text[index:])


def test_plan_exits_zero_and_prints_plan_hash(env):
    code, out, _err = _invoke(env, ['schema', 'plan', '--target', 'schema'])

    assert code == 0
    payload = _json_tail(out)
    assert len(payload['plan_hash']) == 64
    assert [step['object'] for step in payload['steps']] == ['a', 'b']
    assert payload['status'] == 'succeeded'


def test_invalid_kind_and_mode_exit_two(env):
    assert _invoke(env, ['nope', 'plan', '--target', 'x'])[0] == 2
    assert _invoke(env, ['schema', 'explode', '--target', 'x'])[0] == 2
    assert _invoke(env, ['schema', 'plan', '--target', 'x',
                         '--options', '[]'])[0] == 2
    _code, _out, err = _invoke(env, ['nope', 'plan', '--target', 'x'])
    assert '用法错误' in err


def test_apply_without_plan_hash_exits_one_with_plan_stale(env):
    code, _out, err = _invoke(env, ['schema', 'apply', '--target', 'schema'])

    assert code == 1
    assert errors.PLAN_STALE in err
    assert errors.REMEDIATION[errors.PLAN_STALE] in err


def test_verify_warn_policy_exits_zero_with_warning(env):
    plan_code, plan_out, _err = _invoke(
        env, ['schema', 'plan', '--target', 'schema'])
    assert plan_code == 0
    plan_hash = _json_tail(plan_out)['plan_hash']

    env[3].report = VerificationReport(
        ok=False, checked=1,
        by_object=[{'object': 'a', 'total': 1, 'ok': 0, 'failed': 1,
                    'skipped': 0}],
        mismatches=[{'object': 'a', 'code': errors.TARGET_DRIFT}])

    code, out, _err = _invoke(
        env, ['schema', 'verify', '--target', 'schema',
              '--plan-hash', plan_hash,
              '--options', json.dumps({'mismatch_policy': 'warn'})])

    assert code == 0
    payload = _json_tail(out)
    assert payload['ok'] is False
    assert payload['warning'] == 'MISMATCHES_FOUND'
    assert payload['mismatches_count'] == 1
