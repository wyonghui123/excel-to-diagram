# -*- coding: utf-8 -*-
"""[M2 2026-12-03] 合同条款规则服务：平台/租户合并 + 运行期求值契约测试。

覆盖:
  · 平台规则继承、租户覆盖、租户 enabled=false 禁用、租户新增；
  · 合同类型过滤、有效期过滤、priority/rule_key 排序、租户隔离；
  · 缓存与发布失效；
  · 与旧 ``triggered_clause_codes`` / ``evaluate`` 语义 parity。

ALLOW_RAW_SQL: 本文件仅在 tmp_path 临时 SQLite 上造数（INSERT contract_types /
contract_clause_rules），不触达主库，故对 raw-SQL 守卫做文件级声明放行。
"""
import importlib.util
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from meta.core.datasource import get_data_source
from meta.services import contract_clause_rule_service as service
from meta.services import strategic_contract_clause_triggers as triggers

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_MIGRATION_PATH = (_PROJECT_ROOT / 'meta' / 'migrations'
                   / 'v446__contract_clause_rules.py')


def _load_migration():
    spec = importlib.util.spec_from_file_location('v446_m2', _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_db(tmp_path) -> Path:
    db_path = tmp_path / 'clause_rules.db'
    db_path.touch()
    migration = _load_migration()
    assert migration.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE IF NOT EXISTS contract_types ('
        'id INTEGER PRIMARY KEY, code TEXT, name TEXT, status TEXT)')
    conn.commit()
    conn.close()
    return db_path


def _insert(db_path: Path, *, tenant_id: int, rule_key: str,
            when: dict, codes: list, contract_type_id=None, priority=100,
            enabled=1, status='active', version='v1',
            effective_from=None, effective_to=None) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'INSERT INTO contract_clause_rules ('
        ' tenant_id, rule_key, contract_type_id, when_json, '
        ' required_clause_codes_json, priority, enabled, status, version, '
        ' effective_from, effective_to) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, rule_key, contract_type_id,
         json.dumps(when, ensure_ascii=False, sort_keys=True),
         json.dumps(codes, ensure_ascii=False, sort_keys=True),
         priority, enabled, status, version, effective_from, effective_to))
    conn.commit()
    conn.close()


def _ds(db_path: Path):
    return get_data_source('sqlite', database=str(db_path))


@pytest.fixture(autouse=True)
def _clear_cache():
    service.invalidate_effective_rules_cache()
    yield
    service.invalidate_effective_rules_cache()


def test_platform_rule_inherited(tmp_path):
    db_path = _prepare_db(tmp_path)
    _insert(db_path, tenant_id=0, rule_key='amount_ge_1000',
            when={'field': 'amount', 'op': '>=', 'value': 1000},
            codes=['CL-A'])

    rules = service.effective_rules(1, None, date(2026, 12, 3), _ds(db_path))

    assert [rule.rule_key for rule in rules] == ['amount_ge_1000']
    assert rules[0].source_layer == 'platform'
    assert rules[0].overridden is False
    assert rules[0].to_rule_dict()['id'] == 'amount_ge_1000'


def test_tenant_override_wins(tmp_path):
    db_path = _prepare_db(tmp_path)
    when_platform = {'field': 'amount', 'op': '>=', 'value': 1000}
    when_tenant = {'field': 'amount', 'op': '>=', 'value': 5000}
    _insert(db_path, tenant_id=0, rule_key='amount_ge',
            when=when_platform, codes=['CL-PLATFORM'], priority=10)
    _insert(db_path, tenant_id=1, rule_key='amount_ge',
            when=when_tenant, codes=['CL-TENANT'], priority=20)

    rules = service.effective_rules(1, None, date(2026, 12, 3), _ds(db_path))

    assert len(rules) == 1
    rule = rules[0]
    assert rule.source_layer == 'tenant'
    assert rule.overridden is True
    assert rule.priority == 20
    assert rule.required_clause_codes == ('CL-TENANT',)
    assert rule.when == when_tenant


def test_tenant_disable_suppresses_platform(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1000}
    _insert(db_path, tenant_id=0, rule_key='amount_ge',
            when=when, codes=['CL-A'])
    _insert(db_path, tenant_id=1, rule_key='amount_ge',
            when=when, codes=['CL-A'], enabled=0)

    assert service.effective_rules(1, None, date(2026, 12, 3),
                                   _ds(db_path)) == []


def test_tenant_addition_and_isolation(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1}
    _insert(db_path, tenant_id=0, rule_key='platform_rule',
            when=when, codes=['CL-P'])
    _insert(db_path, tenant_id=1, rule_key='tenant_one_rule',
            when=when, codes=['CL-T1'])

    tenant_one = service.effective_rules(1, None, date(2026, 12, 3),
                                         _ds(db_path))
    tenant_two = service.effective_rules(2, None, date(2026, 12, 3),
                                         _ds(db_path))

    assert {rule.rule_key for rule in tenant_one} == {
        'platform_rule', 'tenant_one_rule'}
    assert {rule.rule_key for rule in tenant_two} == {'platform_rule'}


def test_contract_type_filter(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1}
    _insert(db_path, tenant_id=0, rule_key='all_types', when=when,
            codes=['CL-ALL'])
    _insert(db_path, tenant_id=0, rule_key='type_one', when=when,
            codes=['CL-1'], contract_type_id=1)

    ds = _ds(db_path)
    type_one = service.effective_rules(1, 1, date(2026, 12, 3), ds)
    type_two = service.effective_rules(1, 2, date(2026, 12, 3), ds)
    no_type = service.effective_rules(1, None, date(2026, 12, 3), ds)

    assert {rule.rule_key for rule in type_one} == {'all_types', 'type_one'}
    assert {rule.rule_key for rule in type_two} == {'all_types'}
    assert {rule.rule_key for rule in no_type} == {'all_types'}


def test_effective_period_filter(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1}
    _insert(db_path, tenant_id=0, rule_key='expired', when=when,
            codes=['CL-E'], effective_to='2026-01-01')
    _insert(db_path, tenant_id=0, rule_key='future', when=when,
            codes=['CL-F'], effective_from='2027-01-01')
    _insert(db_path, tenant_id=0, rule_key='covering', when=when,
            codes=['CL-C'], effective_from='2026-01-01',
            effective_to='2099-12-31')

    rules = service.effective_rules(1, None, date(2026, 12, 3),
                                    _ds(db_path))

    assert [rule.rule_key for rule in rules] == ['covering']


def test_ordering_priority_then_rule_key(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1}
    _insert(db_path, tenant_id=0, rule_key='b', when=when, codes=['CL-B'],
            priority=1)
    _insert(db_path, tenant_id=0, rule_key='a', when=when, codes=['CL-A'],
            priority=2)
    _insert(db_path, tenant_id=0, rule_key='c', when=when, codes=['CL-C'],
            priority=1)

    rules = service.effective_rules(1, None, date(2026, 12, 3),
                                    _ds(db_path))

    assert [rule.rule_key for rule in rules] == ['b', 'c', 'a']


def test_cache_invalidated_after_write(tmp_path):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1000}
    _insert(db_path, tenant_id=0, rule_key='amount_ge',
            when=when, codes=['CL-PLATFORM'])
    ds = _ds(db_path)

    first = service.effective_rules(1, None, date(2026, 12, 3), ds)
    assert first[0].required_clause_codes == ('CL-PLATFORM',)

    _insert(db_path, tenant_id=1, rule_key='amount_ge',
            when=when, codes=['CL-TENANT'])
    cached = service.effective_rules(1, None, date(2026, 12, 3), ds)
    assert cached[0].required_clause_codes == ('CL-PLATFORM',)

    service.invalidate_effective_rules_cache()
    refreshed = service.effective_rules(1, None, date(2026, 12, 3), ds)
    assert refreshed[0].required_clause_codes == ('CL-TENANT',)
    assert refreshed[0].source_layer == 'tenant'


def test_trigger_parity_with_legacy_rules(tmp_path, monkeypatch):
    db_path = _prepare_db(tmp_path)
    rows = [
        ('r1', {'field': 'amount', 'op': '>=', 'value': 50000}, ['CL-A']),
        ('r2', {'field': 'amount', 'op': '>', 'value': 200000}, ['CL-B']),
        ('r3', {'field': 'counterparty_type', 'op': '==',
                'value': 'supplier'}, ['CL-E']),
        ('r4', {'field': 'counterparty_type', 'op': 'in',
                'value': ['supplier', 'partner']}, ['CL-G']),
    ]
    for key, when, codes in rows:
        _insert(db_path, tenant_id=0, rule_key=key, when=when, codes=codes)

    ds = _ds(db_path)
    monkeypatch.setattr(service, '_resolve_ds', lambda _ds=None: ds)

    contract = {'amount': 100000, 'counterparty_type': 'supplier'}
    expected = triggers.evaluate(contract, [
        {'id': key, 'when': when, 'required_clause_codes': codes}
        for key, when, codes in rows])

    assert triggers.triggered_clause_codes(contract) == expected
    assert expected == ['CL-A', 'CL-E', 'CL-G']

    loaded = triggers.load_rules()
    assert {rule['id'] for rule in loaded} == {'r1', 'r2', 'r3', 'r4'}


def test_rules_for_contract_derives_context(tmp_path, monkeypatch):
    db_path = _prepare_db(tmp_path)
    when = {'field': 'amount', 'op': '>=', 'value': 1}
    _insert(db_path, tenant_id=0, rule_key='type_one', when=when,
            codes=['CL-1'], contract_type_id=1, priority=1)
    _insert(db_path, tenant_id=1, rule_key='tenant_one', when=when,
            codes=['CL-T1'], priority=2)

    ds = _ds(db_path)
    monkeypatch.setattr(service, '_resolve_ds', lambda _ds=None: ds)

    contract = {'tenant_id': 2, 'contract_type_id': 1,
                'effective_from': '2026-12-03'}
    rules = service.rules_for_contract(contract)

    assert {rule['id'] for rule in rules} == {'type_one'}

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
