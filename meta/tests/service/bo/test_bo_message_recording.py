# -*- coding: utf-8 -*-
"""BO 结果边界 → message_occurrences（spec §16.1）。"""

import importlib.util
import os
import sys
import tempfile
import types

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.action_context import ActionResult
from meta.core.bo_framework import _error_to_message, bo_framework
from meta.core.sql_adapters import SQLiteAdapter

pytestmark = pytest.mark.integration

_MIGRATION_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql')
_MIGRATION_V287 = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'v287__message_center_messages.py')


def _execute_sql_file(adapter, path):
    with open(path, encoding='utf-8') as f:
        content = f.read()
    for statement in content.split(';'):
        lines = [ln for ln in statement.splitlines() if not ln.strip().startswith('--')]
        sql = '\n'.join(lines).strip()
        if sql:
            adapter.execute(sql)


def _run_v287(db_path):
    spec = importlib.util.spec_from_file_location('v287_message_center', _MIGRATION_V287)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.migrate(db_path) is True


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=db_file.name)
    _execute_sql_file(adapter, _MIGRATION_SQL)
    adapter.commit()
    _run_v287(db_file.name)
    return adapter


def _context(ds, transaction_id='tx-bo-1'):
    return types.SimpleNamespace(
        data_source=ds,
        transaction_id=transaction_id,
        user_id=7,
        old_data=None,
    )


def test_required_error_maps_to_val_0001():
    message = _error_to_message({
        'field_id': 'name', 'field_name': '名称',
        'rule': 'required', 'message': '名称 为必填项',
        'message_code': '', 'error_code': 'data_invalid',
    })
    assert message['message_code'] == 'VAL-0001'
    assert message['message_type'] == 'E'
    assert message['params'] == {'field_name': '名称'}
    assert message['text'] == '名称 为必填项'
    assert message['source'] == 'validation'


def test_other_rule_maps_to_val_0002():
    message = _error_to_message({
        'field_id': 'code', 'field_name': '编码',
        'rule': 'unique_scope', 'message': '编码重复',
    })
    assert message['message_code'] == 'VAL-0002'
    assert message['params']['field_name'] == '编码'
    assert message['params']['reason'] == '编码重复'


def test_unmappable_error_is_skipped():
    assert _error_to_message('boom') is None
    assert _error_to_message({'message': '无规则无消息号'}) is None


def test_record_result_messages_writes_occurrence():
    ds = _make_ds()
    result = ActionResult(success=False, message='校验失败', errors=[{
        'field_id': 'name', 'field_name': '名称', 'rule': 'required',
        'message': '名称 为必填项',
    }])
    bo_framework._record_result_messages(
        types.SimpleNamespace(id='product'), 'crud_create', {'name': ''},
        _context(ds), result,
    )

    rows = ds.find('message_occurrences', filters={'transaction_id': 'tx-bo-1'})
    assert len(rows) == 1
    row = rows[0]
    assert row['message_code'] == 'VAL-0001'
    assert row['message_type'] == 'E'
    assert row['object_type'] == 'product'
    assert row['user_id'] == 7
    assert row['text'] == '名称 为必填项'


def test_same_transaction_is_deduped():
    ds = _make_ds()
    result = ActionResult(success=False, errors=[{
        'field_id': 'name', 'field_name': '名称', 'rule': 'required', 'message': '必填',
    }])
    for _ in range(2):
        bo_framework._record_result_messages(
            types.SimpleNamespace(id='product'), 'crud_create', {},
            _context(ds, 'tx-bo-dup'), result,
        )
    rows = ds.find('message_occurrences', filters={'transaction_id': 'tx-bo-dup'})
    assert len(rows) == 1


def test_record_failure_is_fail_open(monkeypatch):
    ds = _make_ds()
    result = ActionResult(success=False, errors=[{
        'field_id': 'name', 'rule': 'required', 'message': '必填',
    }])

    class _Boom:
        def __init__(self, *args, **kwargs):
            raise RuntimeError('recorder down')

    monkeypatch.setattr('meta.services.message_recorder.MessageRecorder', _Boom)
    # 不抛异常，业务结果保持原样
    bo_framework._record_result_messages(
        types.SimpleNamespace(id='product'), 'crud_create', {}, _context(ds), result)
    assert result.success is False
    assert ds.find('message_occurrences') == []


def test_success_result_is_not_recorded():
    ds = _make_ds()
    bo_framework._record_result_messages(
        types.SimpleNamespace(id='product'), 'crud_create', {},
        _context(ds), ActionResult(success=True))
    assert ds.find('message_occurrences') == []


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
