# -*- coding: utf-8 -*-
"""合同条款规则表与配置发布闸门（spec-rule-model-scope v1.1 §9.3.2 / §9.8 M1）。

覆盖：
  1. 迁移建表 + 索引，重复执行幂等（migrate / verify）；
  2. 部分唯一索引只约束 active 行：同租户同 rule_key 仅一条 active；
  3. 租户隔离：tenant_id=0 与 tenant_id=N 可并存同 rule_key；
  4. 配置期拒绝非法规则（op 白名单 / value 缺失 / 空条款编码 / 期限倒置 / 引用不存在）；
  5. 草稿 → 发布 → 同键新版本发布后旧版置 inactive；
  6. 种子导入幂等：重复导入不重复插入。

同库隔离：仅使用 tmp_path 临时 SQLite，不读写主库。

ALLOW_RAW_SQL: 本文件在临时库上执行迁移 DDL 与断言查询，不触达主库，
故对 raw-SQL 守卫做文件级声明放行。
"""

import importlib.util
import json
import os
import sqlite3
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.datasource import get_data_source  # noqa: E402
from meta.services.rule_config_publish_service import (  # noqa: E402
    RuleConfigError,
    RuleConfigPublishService,
)

pytestmark = pytest.mark.integration

VALID_RULE = {
    'rule_key': 'amount_ge_1000',
    'contract_type_id': 1,
    'when_json': json.dumps({'field': 'total_amount', 'op': '>=', 'value': 1000}),
    'required_clause_codes_json': json.dumps(['LEGAL_REVIEW']),
    'priority': 100,
    'enabled': True,
    'version': '1',
    'description': '金额超过 1000 必须法务复核',
}


def _load_migration():
    path = os.path.join(_PROJECT_ROOT, 'meta', 'migrations',
                        'v446__contract_clause_rules.py')
    spec = importlib.util.spec_from_file_location('v446_contract_clause_rules', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_db(tmp_path):
    """空库 → 迁移 → 最小合同类型表（供引用校验）。"""
    v446 = _load_migration()
    db_path = tmp_path / 'contract_clause.db'
    sqlite3.connect(str(db_path)).close()
    assert v446.migrate(db_path) is True
    assert v446.migrate(db_path) is True  # 幂等
    assert v446.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE contract_types ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " code VARCHAR(40) NOT NULL,"
        " name VARCHAR(120) NOT NULL,"
        " status VARCHAR(20) NOT NULL DEFAULT 'active',"
        " tenant_id INTEGER NOT NULL DEFAULT 1);"
        "INSERT INTO contract_types (id, code, name, status)"
        " VALUES (1, 'sales', '销售合同', 'active');"
    )
    conn.commit()
    conn.close()
    return v446, db_path


def _service(db_path, monkeypatch):
    ds = get_data_source('sqlite', database=str(db_path))
    service = RuleConfigPublishService(data_source=ds)
    monkeypatch.setattr(service, '_invalidate', lambda: None)
    return service, ds


def _rows(ds, sql, params=()):
    return [dict(row) for row in ds.query(sql, params) or []]


def test_migration_creates_table_and_indexes(tmp_path):
    _v446, db_path = _prepare_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(contract_clause_rules)').fetchall()}
        assert {'rule_key', 'contract_type_id', 'when_json',
                'required_clause_codes_json', 'priority', 'enabled', 'status',
                'version', 'effective_from', 'effective_to', 'tenant_id'} <= columns
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='contract_clause_rules'").fetchall()}
        assert 'uq_contract_clause_rule_active' in indexes
        assert 'idx_contract_clause_rule_lookup' in indexes
    finally:
        conn.close()


def test_partial_unique_and_tenant_isolation(tmp_path):
    _v446, db_path = _prepare_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    insert = (
        "INSERT INTO contract_clause_rules "
        "(tenant_id, rule_key, when_json, required_clause_codes_json, status) "
        "VALUES (?, ?, '{}', '[]', ?)")
    try:
        conn.execute(insert, (0, 'same_key', 'active'))
        conn.execute(insert, (1, 'same_key', 'active'))
        # 非 active 不受部分唯一索引约束
        conn.execute(insert, (0, 'same_key', 'inactive'))
        conn.execute(insert, (0, 'same_key', 'draft'))
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (0, 'same_key', 'active'))
            conn.commit()
        conn.rollback()
    finally:
        conn.close()


@pytest.mark.parametrize('patch, expected', [
    ({'when_json': json.dumps({'field': 'total_amount', 'op': '*', 'value': 1})},
     'when_json.op'),
    ({'when_json': json.dumps({'field': 'total_amount', 'op': '>='})},
     'value 不能缺失'),
    ({'when_json': json.dumps({'field': 'total_amount', 'op': 'in', 'value': 1})},
     'value 必须是数组'),
    ({'required_clause_codes_json': json.dumps([])},
     'required_clause_codes_json'),
    ({'required_clause_codes_json': json.dumps([''])},
     '空条款编码'),
    ({'effective_from': '2026-12-31', 'effective_to': '2026-01-01'},
     'effective_from 不能晚于'),
    ({'contract_type_id': 999}, '合同类型不存在'),
    ({'priority': 100000}, 'priority 必须在'),
])
def test_validate_rejects_bad_rule(tmp_path, monkeypatch, patch, expected):
    _v446, db_path = _prepare_db(tmp_path)
    service, _ds = _service(db_path, monkeypatch)
    payload = dict(VALID_RULE, **patch)
    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('contract_clause_rule', payload)
    assert expected in str(exc.value)


def test_draft_publish_supersede(tmp_path, monkeypatch):
    _v446, db_path = _prepare_db(tmp_path)
    service, ds = _service(db_path, monkeypatch)

    draft = service.save_draft('contract_clause_rule', VALID_RULE)
    assert draft['status'] == 'draft'
    assert draft['row']['rule_key'] == 'amount_ge_1000'

    first = service.publish('contract_clause_rule', draft_id=draft['id'])
    assert first['status'] == 'active'

    # 同 rule_key 再存草稿并发布：旧 active 置 inactive
    second_payload = dict(
        VALID_RULE,
        when_json=json.dumps({'field': 'total_amount', 'op': '>=', 'value': 5000}),
        version='2')
    draft2 = service.save_draft('contract_clause_rule', second_payload)
    second = service.publish('contract_clause_rule', draft_id=draft2['id'])
    assert second['superseded'] == 1

    active = _rows(ds, "SELECT rule_key, version FROM contract_clause_rules "
                       "WHERE tenant_id = 1 AND status = 'active'")
    assert active == [{'rule_key': 'amount_ge_1000', 'version': '2'}]


def test_seed_import_is_idempotent(tmp_path, monkeypatch):
    v446, db_path = _prepare_db(tmp_path)
    seed = tmp_path / 'clause_triggers.yaml'
    seed.write_text(
        'version: 7\n'
        'rules:\n'
        '  - id: amount_ge_1000\n'
        '    when: {field: total_amount, op: ">=", value: 1000}\n'
        '    required_clause_codes: [LEGAL_REVIEW]\n',
        encoding='utf-8')
    monkeypatch.setattr(v446, 'SEED_PATH', seed)

    conn = sqlite3.connect(str(db_path))
    try:
        v446._do_seed(conn)
        conn.commit()
        v446._do_seed(conn)
        conn.commit()
        rows = conn.execute(
            "SELECT tenant_id, rule_key, status, version FROM contract_clause_rules"
        ).fetchall()
    finally:
        conn.close()

    assert rows == [(0, 'amount_ge_1000', 'active', '7')]