# ALLOW_RAW_SQL: 规则引擎与 v588 种子测试直查临时库/内存库副作用
# -*- coding: utf-8 -*-
"""全渠道 O2-T1 · 规则引擎门面与 v588 履约种子测试。"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

import pytest

from meta.migrations import v586__omni_policy_metadata as v586
from meta.migrations import v588__omni_fulfillment_seed as v588
from meta.services.omni_common import OmniError
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.omni_rule_engine import (
    OmniRuleEngine, get_action_handler, register_action_handler,
)
from meta.tests.omni.omni_fixtures import add_rule, build_omni_conn
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def test_rule_engine_evaluate_and_execute_custom_handler():
    _conn, ds = build_omni_conn(shared_profile=False)
    add_rule(ds, 'GIFT_HIGH', 'gift',
             {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
             {'type': 'add_gift_line', 'params': {'item_id': 77, 'qty': 1}},
             priority=10, is_stop_on_match=1)
    calls = []

    def _handler(params, context):
        calls.append((params, context.get('order_id')))
        return {'gift_added': True, 'item_id': params['item_id']}

    old = get_action_handler('add_gift_line')
    register_action_handler('add_gift_line', _handler)
    try:
        engine = OmniRuleEngine(ds)
        result = engine.evaluate_and_execute(
            'gift', {'order_amount': 150, 'order_id': 88},
            trace_key='so:88:gift', biz_object_id=88)
        assert result['matched'] is True
        assert result['executed_actions'][0]['action_type'] == 'add_gift_line'
        assert result['executed_actions'][0]['output']['item_id'] == 77
        assert calls == [({'item_id': 77, 'qty': 1}, 88)]
        logs = ds.query(
            "SELECT * FROM rule_hit_logs WHERE trace_key='so:88:gift'")
        assert len(logs) == 1 and logs[0]['outcome'] == 'applied'
        # 幂等重放
        engine.evaluate_and_execute(
            'gift', {'order_amount': 150, 'order_id': 88},
            trace_key='so:88:gift', biz_object_id=88)
        assert len(ds.query(
            "SELECT * FROM rule_hit_logs WHERE trace_key='so:88:gift'")) == 1
        # 白名单拒绝
        with pytest.raises(OmniError) as exc:
            engine.validate_rule(
                'gift', {'all': [{'field': 'secret', 'op': 'eq', 'value': 1}]},
                {'type': 'add_gift_line'})
        assert exc.value.code == 'RULE_FIELD_NOT_ALLOWED'
    finally:
        if old is not None:
            register_action_handler('add_gift_line', old)


def test_v588_seed_idempotent_verify_rollback_and_rules_valid(tmp_path):
    conn = new_compat_conn('omni_v588.db', tmp_path=tmp_path)
    try:
        conn.executescript("""
            CREATE TABLE task_kind_profiles (
                id INTEGER PRIMARY KEY,
                kind VARCHAR(40) NOT NULL, label VARCHAR(50) NOT NULL,
                category VARCHAR(20) NOT NULL,
                is_warehouse_task_required INTEGER NOT NULL DEFAULT 0,
                transaction_profile VARCHAR(30) NOT NULL,
                stock_mode VARCHAR(10) NOT NULL DEFAULT 'any',
                allowed_doc_ref_types VARCHAR(200),
                allowed_group_types VARCHAR(200),
                result_profile VARCHAR(30) NOT NULL DEFAULT 'none',
                is_mobile_enabled INTEGER NOT NULL DEFAULT 0,
                mobile_profile VARCHAR(40) NOT NULL DEFAULT 'none',
                is_offline_allowed INTEGER NOT NULL DEFAULT 0,
                offline_ttl_minutes INTEGER NOT NULL DEFAULT 4320,
                phase VARCHAR(10) NOT NULL DEFAULT 'P1',
                is_enabled INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME NOT NULL,
                tenant_id INTEGER NOT NULL DEFAULT 1,
                UNIQUE (tenant_id, kind)
            );
            CREATE TABLE menus (
                id INTEGER PRIMARY KEY,
                menu_code VARCHAR(200) UNIQUE NOT NULL,
                menu_name VARCHAR(200) NOT NULL, menu_path VARCHAR(500),
                page_type VARCHAR(200) NOT NULL DEFAULT 'object_list',
                object_types TEXT, primary_object_type VARCHAR(100),
                bo_bindings TEXT, required_permissions TEXT,
                required_any_permission INTEGER DEFAULT 0,
                data_permission_hint TEXT, page_config TEXT,
                parent_menu VARCHAR(200), icon VARCHAR(200), color VARCHAR(50),
                description VARCHAR(500), sort_order INTEGER DEFAULT 0,
                is_active INTEGER DEFAULT 1, show_in_sidebar INTEGER DEFAULT 1,
                auto_generated INTEGER DEFAULT 0
            );
        """)
        conn.commit()
        with redirect_stdout(io.StringIO()):
            v586.migrate_conn(conn)
            v588.migrate_conn(conn)
        conn.commit()
        assert v588.verify_conn(conn) is True
        # 幂等重跑
        with redirect_stdout(io.StringIO()):
            result = v588.migrate_conn(conn)
        assert result == {'task_kinds': 0, 'rules': 0, 'menus': 0}
        assert v588.verify_conn(conn) is True
        # 直查 DB
        kinds = [row[0] for row in conn.execute(
            'SELECT kind FROM task_kind_profiles ORDER BY kind').fetchall()]
        assert set(kinds) == {
            'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
            'return_inspect', 'replenish', 'curbside_checkin', 'atp_calibrate',
            'offline_conflict', 'channel_off_shelf', 'store_short_pick',
            'promise_recalc', 'pickup_slot_release'}
        rules = conn.execute(
            'SELECT rule_key, rule_type, condition, action FROM '
            'order_processing_rules ORDER BY rule_key').fetchall()
        assert {row[0] for row in rules} == {
            'ROUTE_DEFAULT', 'REDISPATCH_DEFAULT', 'REVIEW_FALLBACK',
            'B2B_ROUTE_DEFAULT', 'B2B_REDISPATCH_DEFAULT',
            'B2B_REVIEW_FALLBACK'}
        service = OmniPolicyService(None)
        for _key, rule_type, condition, action in rules:
            service.validate_rule_payload(rule_type, json.loads(condition),
                                          json.loads(action))
        menu = conn.execute(
            "SELECT menu_name, menu_path, required_permissions FROM menus "
            "WHERE menu_code='omni_store_workbench'").fetchone()
        assert menu[0] == '门店履约工作台'
        assert menu[1] == '/omni/store-workbench'
        assert 'location_fulfillment_profile:read' in json.loads(menu[2])

        with redirect_stdout(io.StringIO()):
            assert v588.rollback_conn(conn) is True
        conn.commit()
        assert v588.verify_conn(conn) is False
    finally:
        conn.close()


def test_b2b_rule_fields_and_default_seed():
    _conn, ds = build_omni_conn(shared_profile=False)
    service = OmniPolicyService(ds)
    # B2B 字段进入规则 DSL 白名单
    service.validate_rule_payload(
        'route',
        {'all': [
            {'field': 'channel', 'op': 'eq', 'value': 'b2b'},
            {'field': 'credit_status', 'op': 'eq', 'value': 'ok'},
            {'field': 'customer_tier_rank', 'op': 'gte', 'value': 2},
            {'field': 'pallet_qty', 'op': 'lte', 'value': 20},
            {'field': 'shipping_method', 'op': 'in',
             'value': ['truck', 'rail']},
        ]},
        {'type': 'select_warehouse', 'params': {}})
    service.validate_rule_payload(
        'review',
        {'all': [
            {'field': 'credit_limit_exceeded', 'op': 'eq', 'value': True},
            {'field': 'is_contract_price', 'op': 'eq', 'value': True},
            {'field': 'payment_terms_days', 'op': 'gt', 'value': 30},
        ]},
        {'type': 'hold_order', 'params': {}})
    add_rule(
        ds, 'B2B_ROUTE_TEST', 'route',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'},
                 {'field': 'credit_status', 'op': 'eq', 'value': 'ok'}]},
        {'type': 'select_warehouse', 'params': {}}, priority=1)
    matched = service.evaluate_rules(
        'route', {'channel': 'b2b', 'credit_status': 'ok'},
        channel='b2b', persist=False)
    assert matched['matched'] is True
    assert matched['hits'][0]['action']['type'] == 'select_warehouse'
    not_matched = service.evaluate_rules(
        'route', {'channel': 'b2b', 'credit_status': 'hold'},
        channel='b2b', persist=False)
    assert not_matched['matched'] is False


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
