# ALLOW_RAW_SQL: O-C4-T1 契约测试在独立临时库直查 CHECK/索引/触发器/枚举种子（v594）
# -*- coding: utf-8 -*-
"""全渠道规则类型契约测试（O-C4-T1）。

校验:
  1. validate 入 RULE_TYPES / YAML enum_values / v594 DDL CHECK / enum 种子 四处一致；
     allocation 不入枚举或 RULE_TYPES；
  2. after_sale 新增 5 条件字段 + 4 动作、validate 快照字段 + 4 动作均被 DSL 接受；
     未知字段/动作/规则类型被拒绝；
  3. v594 重建两表 CHECK 后旧数据行数、索引、只追加触发器保留；
     重复执行幂等、verify 通过、rollback 仅撤销枚举值。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.omni_rules_dsl import (
    ACTION_WHITELIST, B2B_FIELDS, CONDITION_FIELDS, RULE_TYPES,
    validate_action, validate_condition,
)
from meta.migrations import v586__omni_policy_metadata as v586
from meta.migrations import v594__omni_validate_rule_type as v594
from meta.migrations._migration_schema import (
    index_names as _ms_index_names,
    trigger_names as _ms_trigger_names,
)
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'
GENERATED_SCHEMA = SCHEMA_DIR / 'generated_schema.sql'

VALIDATE_FIELDS = (
    'channel', 'shop_id', 'order_source', 'customer_tier', 'customer_status',
    'credit_status', 'credit_available', 'credit_hold', 'payment_terms',
    'po_required', 'po_present', 'contract_price_status',
    'qty_rule_violation', 'order_amount', 'line_qty', 'payment_status',
    'risk_level', 'item_tag',
)
VALIDATE_ACTIONS = (
    'allow_order', 'hold_for_validation', 'reject_order', 'require_approval',
)
AFTER_SALE_NEW_FIELDS = (
    'buyer_tier', 'return_rate', 'return_count_90d', 'warranty_status',
    'disposition_suggested',
)
AFTER_SALE_NEW_ACTIONS = (
    'apply_return_fee', 'chargeback_deduction', 'early_refund_on_first_scan',
    'assign_disposition',
)

BASE_ENUM_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    dimension_schema TEXT,
    description TEXT,
    created_at TEXT
);
CREATE TABLE enum_values (
    enum_type_id TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (enum_type_id, code)
);
"""

OLD_RULE_TYPES = (
    'review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch',
    'settlement', 'member_earn',
)


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _rule_type_enum_values(path: Path) -> list:
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    field = [item for item in data['fields'] if item['id'] == 'rule_type'][0]
    values = field['enum_values']
    if values and isinstance(values[0], dict):
        return [item['value'] for item in values]
    return list(values)


def test_validate_rule_type_four_way_consistent():
    expected = set(RULE_TYPES)
    assert expected == set(OLD_RULE_TYPES) | {'validate'}
    assert 'allocation' not in expected
    assert set(v594.ALL_RULE_TYPES) == expected
    assert len(v594.ALL_RULE_TYPES) == len(expected) == 9
    assert {code for code, _, _ in v594.NEW_ENUM_VALUES} == {'validate'}

    for name in ('order_processing_rule.yaml', 'rule_hit_log.yaml'):
        codes = _rule_type_enum_values(SCHEMA_DIR / name)
        assert set(codes) == expected, name
        assert 'allocation' not in codes, name

    base_enum = [item for item in v586.NEW_ENUMS
                 if item[0] == v594.ENUM_TYPE_ID][0]
    base_codes = {value[0] for value in base_enum[3]}
    assert base_codes == set(OLD_RULE_TYPES)
    assert base_codes | {'validate'} == expected

    for table, ddl in v594.TABLE_DDLS.items():
        normalized = _norm(ddl)
        for code in expected:
            assert "'%s'" % code in normalized, (table, code)
        assert "'allocation'" not in normalized, table

    generated = _norm(GENERATED_SCHEMA.read_text(encoding='utf-8'))
    for table, ddl in v594.TABLE_DDLS.items():
        assert _norm(ddl) in generated, table


def test_dsl_registry_and_extensions():
    assert set(CONDITION_FIELDS) == set(RULE_TYPES)
    assert set(ACTION_WHITELIST) == set(RULE_TYPES)
    for rule_type in RULE_TYPES:
        assert CONDITION_FIELDS[rule_type], rule_type
        assert ACTION_WHITELIST[rule_type], rule_type
    for rule_type in RULE_TYPES:
        if rule_type == 'member_earn':
            assert not (B2B_FIELDS & CONDITION_FIELDS[rule_type])
        else:
            assert B2B_FIELDS <= CONDITION_FIELDS[rule_type], rule_type

    assert set(VALIDATE_FIELDS) <= CONDITION_FIELDS['validate']
    for field in VALIDATE_FIELDS:
        assert validate_condition(
            'validate', {'field': field, 'op': 'eq', 'value': 'x'}) == []
    assert set(VALIDATE_ACTIONS) <= ACTION_WHITELIST['validate']
    for action in VALIDATE_ACTIONS:
        assert validate_action('validate', {'type': action}) == []

    for field in AFTER_SALE_NEW_FIELDS:
        assert validate_condition(
            'after_sale', {'field': field, 'op': 'eq', 'value': 'x'}) == []
    for action in AFTER_SALE_NEW_ACTIONS:
        assert validate_action('after_sale', {'type': action}) == []

    assert validate_condition(
        'validate', {'field': 'not_a_field', 'op': 'eq', 'value': 1}
    ) == ['RULE_FIELD_NOT_ALLOWED:not_a_field']
    assert validate_action(
        'validate', {'type': 'not_an_action'}
    ) == ['RULE_ACTION_NOT_ALLOWED:not_an_action']
    assert validate_condition(
        'allocation', {'field': 'order_amount', 'op': 'gt', 'value': 0}
    ) == ['RULE_TYPE_INVALID']
    assert validate_action(
        'allocation', {'type': 'allow_order'}
    ) == ['RULE_TYPE_INVALID']


def _create_old_db(conn) -> None:
    conn.executescript(BASE_ENUM_DDL)
    for table in v594.TABLES:
        ddl = [sql for sql in v586.TABLE_SQLS if table in sql][0]
        assert "'validate'" not in ddl
        conn.execute(ddl)
    for sql in v586.INDEX_SQLS:
        if any(table in sql for table in v594.TABLES):
            conn.execute(sql)
    for _name, sql in v594.APPEND_ONLY_TRIGGERS:
        conn.execute(sql)
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES (?, '全渠道规则类型', 'rule', 'locked')",
        (v594.ENUM_TYPE_ID,))
    for index, code in enumerate(OLD_RULE_TYPES, start=1):
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
            'sort_order, is_active, is_system) VALUES (?, ?, ?, ?, ?, 1, 0)',
            (v594.ENUM_TYPE_ID, code, code, code.upper(), index))
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, condition, action, tenant_id, uid) VALUES "
        "('k_review', '审单规则', 'review', 'all', '{}', "
        "'{\"type\": \"auto_confirm\"}', 1, 'uid-opr-1')")
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, condition, action, tenant_id, uid) VALUES "
        "('k_after', '售后规则', 'after_sale', 'all', '{}', "
        "'{\"type\": \"allow_return\"}', 1, 'uid-opr-2')")
    conn.execute(
        "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
        "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
        "decided_at, tenant_id, uid) VALUES "
        "(1, 1, 'review', 'sales_order', 1, 'so:1:review', 1, 'applied', "
        "'2026-12-16 10:00:00', 1, 'uid-hit-1')")
    conn.execute(
        "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
        "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
        "decided_at, tenant_id, uid) VALUES "
        "(2, 1, 'after_sale', 'after_sale_case', 2, 'case:2:after_sale', 1, "
        "'applied', '2026-12-16 10:01:00', 1, 'uid-hit-2')")


def _index_names(conn, table: str) -> set:
    # PG 重建表时约束索引会临时重名（table_pkey → table_pkey1），非显式索引不参与对比
    return {name for name in _ms_index_names(conn, table)
            if not name.startswith(table + '_pkey')}


def _trigger_names(conn, table: str) -> set:
    return set(_ms_trigger_names(conn))


def test_v594_rebuild_preserves_rows_indexes_triggers(tmp_path):
    conn = new_compat_conn('omni_v594.db', tmp_path=tmp_path)
    try:
        _create_old_db(conn)
        conn.commit()

        before_counts = {table: conn.execute(
            'SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in v594.TABLES}
        before_indexes = {table: _index_names(conn, table)
                          for table in v594.TABLES}
        before_triggers = _trigger_names(conn, 'rule_hit_logs')
        assert before_counts == {'order_processing_rules': 2, 'rule_hit_logs': 2}
        assert set(v594.TRIGGER_NAMES) <= before_triggers

        conn.execute('BEGIN IMMEDIATE')
        result = v594.migrate_conn(conn)
        conn.commit()
        assert result['rebuilt'] == {
            'order_processing_rules': True, 'rule_hit_logs': True}
        assert result['enum_values'] == 1

        after_counts = {table: conn.execute(
            'SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in v594.TABLES}
        assert after_counts == before_counts
        for table in v594.TABLES:
            assert _index_names(conn, table) >= before_indexes[table]
            for index_sql in v594.TABLE_INDEX_SQLS[table]:
                name = index_sql.split('EXISTS ', 1)[1].split(' ', 1)[0]
                assert name in _index_names(conn, table)
        assert set(v594.TRIGGER_NAMES) <= _trigger_names(conn, 'rule_hit_logs')
        assert v594.verify_conn(conn) is True

        codes = {row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?',
            (v594.ENUM_TYPE_ID,)).fetchall()}
        assert codes == set(RULE_TYPES)

        # 旧表 CHECK 只允许 8 值，重建后 validate 可写入；allocation 仍被拒
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
                "condition, action, tenant_id) VALUES "
                "('k_alloc', '分配', 'allocation', '{}', '{}', 1)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
                "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
                "decided_at, tenant_id) VALUES (0, 0, 'allocation', "
                "'sales_order', 9, 'so:9:alloc', 0, 'skipped', "
                "'2026-12-16 10:02:00', 1)")
        conn.execute(
            "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
            "channel, condition, action, tenant_id, uid) VALUES "
            "('k_validate', '预占前校验', 'validate', 'b2b', '{}', "
            "'{\"type\": \"allow_order\"}', 1, 'uid-opr-3')")
        conn.execute(
            "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
            "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
            "decided_at, tenant_id, uid) VALUES (0, 0, 'validate', 'sales_order', "
            "9, 'so:9:validate', 0, 'skipped', '2026-12-16 10:03:00', 1, "
            "'uid-hit-3')")
        conn.commit()

        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute("UPDATE rule_hit_logs SET outcome = 'skipped'")
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('DELETE FROM rule_hit_logs')
        conn.rollback()

        # 幂等重跑：不再重建、不重复插枚举
        conn.execute('BEGIN IMMEDIATE')
        again = v594.migrate_conn(conn)
        conn.commit()
        assert again == {
            'rebuilt': {'order_processing_rules': False, 'rule_hit_logs': False},
            'enum_values': 0}
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id=? AND code=?",
            (v594.ENUM_TYPE_ID, 'validate')).fetchone()[0] == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM order_processing_rules').fetchone()[0] == 3
        assert conn.execute(
            'SELECT COUNT(*) FROM rule_hit_logs').fetchone()[0] == 3
        assert v594.verify_conn(conn) is True

        assert v594.rollback_conn(conn) is True
        conn.commit()
        assert conn.execute(
            "SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?",
            (v594.ENUM_TYPE_ID, 'validate')).fetchone() is None
        # rollback 仅撤枚举值，CHECK 仍保留 validate 以兼容已写入数据
        conn.execute(
            "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
            "channel, condition, action, tenant_id, uid) VALUES "
            "('k_validate2', '预占前校验2', 'validate', 'b2b', '{}', "
            "'{\"type\": \"allow_order\"}', 1, 'uid-opr-4')")
        conn.commit()
        assert v594.verify_conn(conn) is False
    finally:
        conn.close()
