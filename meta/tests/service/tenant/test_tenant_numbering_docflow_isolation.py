# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: L3b 取号/doc_flow 双租户隔离矩阵在临时 SQLite 库自建状态表与规则表验证隔离。
# ALLOW_SQLITE_SYNTAX: 临时 SQLite 库建表/种子验证双租户行为。
"""L3b 取号 / doc_flow 运行期双租户隔离矩阵（spec-tenant-bo-generalization-2026-12-24）。"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.tenant_context import tenant_scope
from meta.services.doc_flow_rule_admin_service import DocFlowRuleAdminService
from meta.services.doc_flow_service import DocFlowService
from meta.tests import test_db_support as _tds
from meta.tests.shared.db_schema import create_audit_logs

pytestmark = pytest.mark.unit


# ────────────────────────────── 取号（number_sequence） ──────────────────────────────
def _config(**overrides):
    base = {
        'code': 'SO_STD',
        'name': '标准订单',
        'pattern': 'SO-{DATE:yyyymm}-{SEQ:6}',
        'scope_fields': None,
        'date_field': 'order_date',
        'start_value': 1,
        'on_exhaust': 'error',
    }
    base.update(overrides)
    return base


def test_number_sequence_counters_isolated_by_tenant():
    """双租户同 code 取号各自从 start_value 起算，互不推进/不串号（前缀 t{tid}: + 计数表租户列）。"""
    ds = _tds.new_compat_conn()
    dates = {'order_date': date(2026, 10, 1)}
    try:
        engine = NumberSequenceEngine(ds)
        with tenant_scope(1):
            assert engine.allocate(_config(), {}, dates) == 'SO-202610-000001'
            assert engine.allocate(_config(), {}, dates) == 'SO-202610-000002'
        with tenant_scope(2):
            assert engine.allocate(_config(), {}, dates) == 'SO-202610-000001'
            assert engine.allocate(_config(), {}, dates) == 'SO-202610-000002'
        with tenant_scope(1):
            assert engine.allocate(_config(), {}, dates) == 'SO-202610-000003'
    finally:
        close = getattr(ds, 'close', None)
        if callable(close):
            close()


# ────────────────────────────── doc_flow 规则池 ──────────────────────────────
_RULE_ID = 'tenant_pool_rule'


def _rule(pool: str) -> dict:
    return {
        'rule_id': _RULE_ID,
        'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': pool,
    }


@pytest.fixture()
def doc_flow_conn(tmp_path):
    conn = sqlite3.connect(str(tmp_path / 'doc_flow_tenant.db'))
    ensure_doc_flow_rule_table(conn)
    create_audit_logs(conn)
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_doc_flow_pool_rules_resolve_per_tenant(doc_flow_conn):
    """平台基线 + 租户覆盖：运行期按当前租户上下文取各自池规则，无覆盖租户回退平台基线。"""
    admin = DocFlowRuleAdminService(doc_flow_conn)
    admin.save_draft(_rule('inventory_issue'), tenant_id=0)
    admin.publish(_RULE_ID, tenant_id=0)
    admin.save_draft(_rule('inventory_return'), tenant_id=5)
    admin.publish(_RULE_ID, tenant_id=5)

    service = DocFlowService(doc_flow_conn, doc_flow_conn)
    with tenant_scope(5):
        rows = {r['rule_id']: r for r in service.list_effective_rules()['rules']}
        assert rows[_RULE_ID]['pool'] == 'inventory_return'
    with tenant_scope(6):
        rows = {r['rule_id']: r for r in service.list_effective_rules()['rules']}
        assert rows[_RULE_ID]['pool'] == 'inventory_issue'
    with tenant_scope(1):
        rows = {r['rule_id']: r for r in service.list_effective_rules()['rules']}
        assert rows[_RULE_ID]['pool'] == 'inventory_issue'
