# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件使用自建临时 SQLite 夹具验证迁移幂等/回滚
"""客户信用 P0 元数据/迁移/声明一致性契约测试。"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest
import yaml

from meta.migrations import v617__customer_credit_phase0 as v617
from meta.services.customer_credit.settings import DEFAULTS

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'


def _load(name: str):
    with open(SCHEMA_DIR / ('%s.yaml' % name), 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def _field(schema, field_id):
    for f in schema.get('fields', []):
        if f.get('id') == field_id:
            return f
    raise AssertionError('缺少字段 %s' % field_id)


def test_profile_schema_contract():
    s = _load('customer_credit_profile')
    assert s['id'] == 'customer_credit_profile'
    assert s['table_name'] == 'customer_credit_profiles'
    f_status = _field(s, 'credit_status')
    assert f_status['default'] == 'normal'
    assert [e['value'] for e in f_status['enum_values']] == ['normal', 'frozen', 'exempt']
    f_strength = _field(s, 'control_strength')
    assert f_strength['default'] == 'block'
    assert [e['value'] for e in f_strength['enum_values']] == [
        'warn', 'special_approval', 'block']
    assert not _field(s, 'scope_key').get('unique')  # 作用域来自组合唯一索引
    assert _field(s, 'credit_limit')['default'] == 0
    assert _field(s, 'tolerance_pct')['default'] == 0
    assert _field(s, 'single_order_limit')['nullable'] is True
    assert _field(s, 'overdue_days_threshold')['nullable'] is True
    # 禁止可变余额/已用额度字段
    ids = {f['id'] for f in s['fields']}
    assert not ({'used_credit', 'available_credit', 'balance'} & ids)
    unique_indexes = [ix for ix in s.get('indexes', []) if ix.get('unique')]
    assert any(ix['fields'] == ['customer_account_id', 'scope_key']
               for ix in unique_indexes)
    perm_seeds = set(s['seeds']['permissions'])
    assert perm_seeds == {
        'customer_credit_profile:create', 'customer_credit_profile:read',
        'customer_credit_profile:update', 'customer_credit_profile:delete',
        'customer_credit_exposure:read',
    }
    params = {p['code']: p['default_value'] for p in s['seeds']['control_parameters']}
    assert params == DEFAULTS
    # 统一默认值真源与迁移种子一致
    assert params == {code: val for code, _n, _t, val, _d in v617.CONTROL_PARAM_SEEDS}


def test_check_log_schema_is_read_only_append_only():
    s = _load('customer_credit_check_log')
    assert s['table_name'] == 'customer_credit_check_logs'
    assert s.get('generic_api_mode') == 'read_only'
    assert set(s['seeds']['permissions']) == {'customer_credit_check_log:read'}
    ids = {f['id'] for f in s['fields']}
    assert 'is_action_allowed' in ids
    assert _field(s, 'is_action_allowed')['type'] == 'boolean'
    assert _field(s, 'rule_results_json')['type'] == 'json'
    assert _field(s, 'exposure_detail_json')['type'] == 'json'
    assert [e['value'] for e in _field(s, 'decision')['enum_values']] == [
        'pass', 'warn', 'block', 'require_approval', 'released']
    assert [e['value'] for e in _field(s, 'enforcement_mode')['enum_values']] == [
        'off', 'shadow', 'enforce']
    assert [e['value'] for e in _field(s, 'check_stage')['enum_values']] == [
        'order_submit', 'order_confirm', 'invoice_post', 'simulate']
    required = {f['id'] for f in s['fields'] if f.get('required')}
    for key in ('check_no', 'customer_account_id', 'profile_scope',
                'source_doc_type', 'source_doc_id', 'source_fingerprint',
                'check_stage', 'as_of_date', 'decision', 'enforcement_mode',
                'is_action_allowed', 'rule_results_json', 'exposure_detail_json'):
        assert key in required
    for f in s['fields']:
        if f['id'] in ('as_of_date',):
            assert not f.get('nullable')


def test_release_request_schema_actions_and_approval():
    s = _load('customer_credit_release_request')
    assert s['table_name'] == 'customer_credit_release_requests'
    assert s.get('generic_api_mode') == 'read_only'
    assert set(s['seeds']['permissions']) == {
        'customer_credit_release_request:read',
        'customer_credit_release_request:create',
        'customer_credit_release_request:cancel',
        'customer_credit_release_request:approve',
    }
    status_values = [e['value'] for e in _field(s, 'status')['enum_values']]
    assert status_values == ['pending', 'approved', 'rejected', 'cancelled', 'consumed']
    assert 'expired' not in status_values  # 过期实时派生，不落状态
    assert _field(s, 'status')['default'] == 'pending'
    assert _field(s, 'approval_task_id')['type'] == 'string'
    assert _field(s, 'approval_task_id')['max_length'] == 64
    assert _field(s, 'check_log_id')['required'] is True
    assert _field(s, 'source_fingerprint')['required'] is True

    approval = s.get('approval') or {}
    assert approval.get('table') == 'customer_credit_release_requests'
    assert approval['decision_actions']['approve'] == 'customer_credit_release_request.approve'
    assert approval['decision_actions']['reject'] == 'customer_credit_release_request.reject'
    assert approval.get('approve_permission') == 'customer_credit_release_request:approve'

    actions = {a['action_ref']: a for a in s.get('action_runtime', [])}
    assert set(actions) == {
        'customer_credit_release_request.create_request',
        'customer_credit_release_request.cancel_request',
        'customer_credit_release_request.approve',
        'customer_credit_release_request.reject',
    }
    assert actions['customer_credit_release_request.create_request']['permission'] == \
        'customer_credit_release_request:create'
    assert actions['customer_credit_release_request.cancel_request']['permission'] == \
        'customer_credit_release_request:cancel'
    for ref in ('approve', 'reject'):
        assert actions['customer_credit_release_request.%s' % ref]['permission'] == \
            'customer_credit_release_request:approve'
    # handler 可导入且可调用
    for action in actions.values():
        module_name, func_name = action['handler'].split(':')
        mod = importlib.import_module(module_name)
        assert callable(getattr(mod, func_name))


def test_migration_seeds_align_and_rollback(tmp_path):
    from meta.tests.shared.customer_credit_env import build_env
    import sqlite3
    ds = build_env(tmp_path)
    # 权限种子
    rows = ds.query('SELECT code FROM permissions')
    codes = {r['code'] for r in rows}
    assert 'customer_credit_profile:create' in codes
    assert 'customer_credit_check_log:read' in codes
    assert 'customer_credit_release_request:approve' in codes
    assert 'customer_credit_exposure:read' in codes
    # 注释：只读对象不得授予写权限
    assert 'customer_credit_check_log:create' not in codes
    assert 'customer_credit_release_request:update' not in codes
    # 表存在
    for table in v617.TABLES:
        assert ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c'] == 0
    # 幂等再次迁移
    assert v617.migrate(Path(tmp_path) / 'customer_credit.db') is True
    assert v617.verify(Path(tmp_path) / 'customer_credit.db') is True
    # 空库回滚
    db2 = Path(tmp_path) / 'rollback.db'
    from meta.tests.shared.customer_credit_env import BASE_DDL
    conn = sqlite3.connect(str(db2))
    try:
        conn.executescript(BASE_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v617.migrate(db2) is True
    assert v617.rollback(db2) is True
    conn = sqlite3.connect(str(db2))
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()
    for table in v617.TABLES:
        assert table not in names
