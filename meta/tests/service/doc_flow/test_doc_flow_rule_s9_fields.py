# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: v678 迁移升级用例需在隔离临时库构造旧结构规则表并写入存量行。
# ALLOW_SQLITE_SYNTAX: 迁移断言用 PRAGMA table_info 查询列，经兼容连接翻译到 PG 目录
"""[S9-2a] 规则 D7/退货声明字段全链路验收（schema/store/normalize/hash/校验/迁移）。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.core.doc_conversion_contract import (
    normalize_rule_declaration, rule_content_hash, validate_rule_definition,
)
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table, get_rule, upsert_rules,
)
from meta.core.rule_provider import get_doc_flow_rule
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit


def _base_rule(**overrides):
    rule = {
        'rule_id': 's9-rule',
        'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'inventory_issue',
    }
    rule.update(overrides)
    return rule


def _codes(issues):
    return {issue['code'] for issue in issues}


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _FakeDS:
    def __init__(self, rule_rows=None, type_rows=None):
        self.rule_rows = list(rule_rows or [])
        self.type_rows = list(type_rows or [])

    def execute(self, sql, params=()):
        if 'type_definitions' in sql:
            return _FakeCursor(self.type_rows)
        if 'COALESCE(edge_kind' in sql:
            return _FakeCursor(self.rule_rows)
        if 'FROM doc_flow_rule' in sql:
            return _FakeCursor([])
        return _FakeCursor([])


# ---------------------------------------------------------------------------
# schema / store / normalize / hash
# ---------------------------------------------------------------------------

def test_store_roundtrip_new_fields_and_normalize_defaults():
    platform_ds = _tds.new_compat_conn()
    ensure_doc_flow_rule_table(platform_ds)
    payload = {
        'rule_id': 's9-store',
        'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction',
        'pool': 'inventory_issue',
        'edge_kind': 'red_ink',
        'reversal_anchor': 'explicit',
        'idem_key_fields': ['qty', 'item_id'],
        'origin_ref_fields': {'doc_type': 'doc_type', 'doc_id': 'doc_id',
                              'line_id': 'id'},
        'return_base_field': 'qty',
    }
    upsert_rules(platform_ds, [payload])
    stored = get_doc_flow_rule(platform_ds, 's9-store')
    for key in ('edge_kind', 'reversal_anchor', 'idem_key_fields',
                'origin_ref_fields', 'return_base_field'):
        assert stored[key] == payload[key]

    defaults = normalize_rule_declaration({'rule_id': 'x'})
    assert defaults['edge_kind'] == 'normal'
    assert defaults['reversal_anchor'] == 'auto'
    assert defaults['idem_key_fields'] == []
    assert defaults['origin_ref_fields'] == {}
    assert defaults['return_base_field'] == ''
    assert rule_content_hash({'rule_id': 'x', 'edge_kind': 'red_ink'}) \
        != rule_content_hash({'rule_id': 'x'})

    # 旧规则（未传新字段）读取仍为默认值
    upsert_rules(platform_ds, [{
        'rule_id': 's9-legacy', 'source_bo': 'a', 'target_bo': 'b'}])
    legacy = get_doc_flow_rule(platform_ds, 's9-legacy')
    assert legacy['edge_kind'] == 'normal'
    assert legacy['reversal_anchor'] == 'auto'
    assert legacy['idem_key_fields'] == []
    assert legacy['origin_ref_fields'] == {}


def test_s9_fields_normalize_roundtrip_and_hash_sensitivity():
    base = normalize_rule_declaration(_base_rule(rule_id="s9-hash"))
    assert normalize_rule_declaration(base) == base
    hash0 = rule_content_hash(base)
    variants = {
        "edge_kind": "red_ink",
        "reversal_anchor": "explicit",
        "idem_key_fields": ["qty"],
        "origin_ref_fields": {"doc_type": "status", "doc_id": "lot_no"},
        "return_base_field": "qty",
    }
    for field, value in variants.items():
        changed = dict(base)
        changed[field] = value
        assert rule_content_hash(changed) != hash0, field


def test_v678_migration_upgrade_idempotent_and_rollback(tmp_path):
    from meta.migrations import v678__doc_flow_rule_s9_fields as v678

    from meta.tests.test_db_support import new_compat_conn

    conn = new_compat_conn('legacy_rule.db', tmp_path=tmp_path)
    try:
        conn.execute(
            "CREATE TABLE doc_flow_rule (tenant_id INTEGER DEFAULT 0, "
            "rule_id TEXT NOT NULL, source_bo TEXT NOT NULL, target_bo TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, rule_id))")
        conn.execute(
            "INSERT INTO doc_flow_rule (tenant_id, rule_id, source_bo, target_bo) "
            "VALUES (0, 'old', 'a', 'b')")
        conn.commit()

        assert v678.migrate_conn(conn) is True
        conn.commit()
        assert v678.verify_conn(conn) is True
        assert v678.migrate_conn(conn) is True
        conn.commit()
        assert v678.verify_conn(conn) is True
        cols = {row[1] for row in conn.execute("PRAGMA table_info(doc_flow_rule)")}
        row = conn.execute(
            "SELECT edge_kind, reversal_anchor, idem_key_fields, origin_ref_fields, "
            "return_base_field FROM doc_flow_rule WHERE rule_id='old'").fetchone()
        assert {'edge_kind', 'reversal_anchor', 'idem_key_fields',
                'origin_ref_fields', 'return_base_field'} <= cols
        assert row == ('normal', 'auto', '[]', '{}', '')
        assert v678.rollback_conn(conn) is True
        assert v678.verify_conn(conn) is True
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 发布校验 V-RR-01..09
# ---------------------------------------------------------------------------

def test_vrr01_invalid_edge_kind_and_normal_with_reverse_anchor():
    issues = validate_rule_definition(_base_rule(edge_kind='weird'),
                                      check_schema=True)
    assert 'DOC_FLOW_RULE_INVALID' in _codes(issues)
    assert all(i.get('fix_hint') for i in issues
               if i['code'] == 'DOC_FLOW_RULE_INVALID')

    issues = validate_rule_definition(
        _base_rule(edge_kind='normal', reversal_anchor='explicit'),
        check_schema=True)
    assert 'DOC_FLOW_RULE_INVALID' in _codes(issues)

    issues = validate_rule_definition(
        _base_rule(edge_kind='red_ink', reversal_anchor='weird',
                   target_bo='customer_invoice'),
        check_schema=True)
    assert 'DOC_FLOW_RULE_INVALID' in _codes(issues)


def test_vrr02_reversal_target_metadata_required():
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-red-unsupported', edge_kind='red_ink',
                   target_bo='inventory_transaction'),
        check_schema=True)
    assert 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED' in _codes(issues)
    assert all(i.get('fix_hint') for i in issues
               if i['code'] == 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED')

    # 目标 BO 声明了 reversal false 同样拒绝
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-red-delivery', edge_kind='counter',
                   target_bo='delivery'),
        check_schema=True)
    assert 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED' in _codes(issues)

    # 目标 BO 有 doc_effect.reversal 声明 → 接受
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-red-ok', edge_kind='red_ink',
                   target_bo='customer_invoice'),
        check_schema=True)
    assert 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED' not in _codes(issues)


def test_vrr04_red_doc_required_when_no_red_semantics():
    fake = _FakeDS(rule_rows=[], type_rows=[])
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-red-nodoc', edge_kind='red_ink',
                   target_bo='shipment'),
        data_source=fake, check_schema=True)
    assert 'DOC_FLOW_RED_DOC_REQUIRED' in _codes(issues)

    # type_definitions.reversal_type_id 存在时视为具备红字语义
    fake_ok = _FakeDS(rule_rows=[], type_rows=[(1,)])
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-red-typedoc', edge_kind='red_ink',
                   target_bo='shipment'),
        data_source=fake_ok, check_schema=True)
    assert 'DOC_FLOW_RED_DOC_REQUIRED' not in _codes(issues)


def test_vrr03_return_origin_and_base_field_metadata():
    bad = validate_rule_definition(_base_rule(
        rule_id='s9-return-bad',
        origin_ref_fields={'doc_type': 'no_such_field', 'doc_id': 'lot_no'},
        return_base_field='qty'), check_schema=True)
    assert 'DOC_FLOW_RETURN_SOURCE_INVALID' in _codes(bad)
    assert all(i.get('fix_hint') for i in bad
               if i['code'] == 'DOC_FLOW_RETURN_SOURCE_INVALID')

    missing_base = validate_rule_definition(_base_rule(
        rule_id='s9-return-nobase',
        origin_ref_fields={'doc_type': 'status', 'doc_id': 'lot_no'}),
        check_schema=True)
    assert 'DOC_FLOW_RETURN_SOURCE_INVALID' in _codes(missing_base)

    non_numeric = validate_rule_definition(_base_rule(
        rule_id='s9-return-textbase',
        origin_ref_fields={'doc_type': 'status', 'doc_id': 'lot_no'},
        return_base_field='lot_no'), check_schema=True)
    assert 'DOC_FLOW_RETURN_SOURCE_INVALID' in _codes(non_numeric)

    ok = validate_rule_definition(_base_rule(
        rule_id='s9-return-ok',
        origin_ref_fields={'doc_type': 'status', 'doc_id': 'lot_no',
                           'line_id': 'item_id'},
        return_base_field='qty'), check_schema=True)
    assert 'DOC_FLOW_RETURN_SOURCE_INVALID' not in _codes(ok)

    wrong_kind = validate_rule_definition(_base_rule(
        rule_id='s9-return-onred', edge_kind='red_ink',
        target_bo='customer_invoice',
        origin_ref_fields={'doc_type': 'status', 'doc_id': 'lot_no'},
        return_base_field='qty'), check_schema=True)
    assert 'DOC_FLOW_RULE_INVALID' in _codes(wrong_kind)


def test_vrr05_idem_key_fields_unknown_field():
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-idem-bad',
                   idem_key_fields=['qty', 'no_such_key']),
        check_schema=True)
    assert 'DOC_FLOW_REVERSAL_ANCHOR_MISSING' in _codes(issues)


def test_vrr06_conflicting_normal_and_red_rule_rejected():
    fake = _FakeDS(rule_rows=[('other-normal', 'normal')])
    issues = validate_rule_definition(
        _base_rule(rule_id='s9-conflict-red', edge_kind='red_ink',
                   target_bo='customer_invoice'),
        data_source=fake, check_schema=True)
    assert 'DOC_FLOW_RULE_CONFLICT' in _codes(issues)


def test_vrr08_vrr09_identity_and_meta_closure_pass():
    from meta.core.doc_flow_rule_fields import classify_field
    for field_name in ('edge_kind', 'reversal_anchor', 'idem_key_fields',
                       'origin_ref_fields', 'return_base_field'):
        assert classify_field(field_name)['status'] == 'consumed'
    issues = validate_rule_definition(_base_rule(), check_schema=True)
    assert 'DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED' not in _codes(issues)
    assert 'DOC_FLOW_RULE_META_INCOMPLETE' not in _codes(issues)

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
