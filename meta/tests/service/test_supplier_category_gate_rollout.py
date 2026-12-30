# -*- coding: utf-8 -*-
"""供应商品类闸门灰度脚本（T4-3）：未命中清单导出与模式切换留痕。"""
# ALLOW_RAW_SQL: 直接构造授权事件 / 参数取值 / 审计最小列桩，验证脚本副作用。

import csv

import pytest


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.scripts.import_supplier_category_launch import SqliteDS
from meta.scripts.supplier_category_gate_rollout import (
    GAP_COLUMNS,
    RolloutError,
    collect_gaps,
    current_mode,
    summarize_gaps,
    switch_mode,
    write_gaps_csv,
)
from meta.tests.shared import crm_p0_support
from meta.tests.shared.schema_subset import create_tables

TABLES = ['vendor_category_authorization_events', 'control_parameter_defs',
          'control_parameter_values', 'audit_logs']


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    create_tables(conn, TABLES, backend='sqlite')
    ds = SqliteDS(conn)
    yield conn, ds
    conn.close()


def _event(conn, *, gate_mode, decision, created_at, reason='SUPPLIER_CATEGORY_MISSING',
           doc_no='PO-1'):
    conn.execute(
        'INSERT INTO vendor_category_authorization_events '
        '(vendor_relation_id, decision, reason_code, gate_mode, as_of, '
        ' document_type, document_no, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [1, decision, reason, gate_mode, created_at[:10],
         'purchase_order', doc_no, created_at])


def _param_def(conn, default_value='warn'):
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, default_value, status, created_at) '
        "VALUES ('supplier.category.gate_mode', '闸门模式', 'procurement', "
        "        'string', ?, 'active', '2026-12-05 00:00:00')",
        [default_value])
    conn.commit()


def test_report_exports_only_warn_denials(env, tmp_path):
    conn, ds = env
    _event(conn, gate_mode='warn', decision='deny', created_at='2026-12-02 10:00:00')
    _event(conn, gate_mode='warn', decision='deny', created_at='2026-12-03 10:00:00',
           doc_no='PO-2')
    _event(conn, gate_mode='enforce', decision='deny', created_at='2026-12-03 11:00:00',
           doc_no='PO-3')
    _event(conn, gate_mode='warn', decision='allow', created_at='2026-12-03 12:00:00',
           doc_no='PO-4')
    _event(conn, gate_mode='warn', decision='deny', created_at='2026-11-30 09:00:00',
           doc_no='PO-5')

    rows = collect_gaps(ds, '2026-12-01', '2026-12-05')
    assert [row['document_no'] for row in rows] == ['PO-1', 'PO-2']
    assert summarize_gaps(rows) == {'SUPPLIER_CATEGORY_MISSING': 2}

    target = write_gaps_csv(rows, str(tmp_path / 'gaps.csv'))
    with open(target, 'r', encoding='utf-8-sig', newline='') as handle:
        exported = list(csv.DictReader(handle))
    assert [row['document_no'] for row in exported] == ['PO-1', 'PO-2']
    assert list(exported[0]) == list(GAP_COLUMNS)


def test_switch_mode_creates_value_and_audit_once(env):
    conn, ds = env
    _param_def(conn)
    assert current_mode(ds) == 'warn'

    result = switch_mode(ds, 'enforce', actor='alice')
    conn.commit()
    assert result['changed'] is True
    assert (result['old'], result['new']) == ('warn', 'enforce')
    assert current_mode(ds) == 'enforce'

    values = ds.query('SELECT id, value FROM control_parameter_values')
    assert len(values) == 1 and values[0]['value'] == 'enforce'
    audits = ds.query(
        'SELECT action, old_value, new_value, user_name FROM audit_logs')
    assert len(audits) == 1
    assert audits[0]['action'] == 'switch_gate_mode'
    assert audits[0]['old_value'] == 'warn'
    assert audits[0]['new_value'] == 'enforce'
    assert audits[0]['user_name'] == 'alice'

    again = switch_mode(ds, 'enforce', actor='alice')
    conn.commit()
    assert again['changed'] is False
    assert len(ds.query('SELECT id FROM control_parameter_values')) == 1
    assert len(ds.query('SELECT id FROM audit_logs')) == 1


def test_switch_mode_updates_existing_global_value(env):
    conn, ds = env
    _param_def(conn, default_value='off')
    conn.execute(
        'INSERT INTO control_parameter_values '
        '(control_parameter_id, specificity_rank, value, status, tenant_id) '
        "VALUES ((SELECT id FROM control_parameter_defs "
        "         WHERE code = 'supplier.category.gate_mode'), 100, 'off', "
        "        'active', 1)")
    conn.commit()

    result = switch_mode(ds, 'warn', actor='bob')
    conn.commit()
    assert result['changed'] is True
    rows = ds.query('SELECT id, value FROM control_parameter_values')
    assert len(rows) == 1
    assert rows[0]['id'] == result['value_id']
    assert rows[0]['value'] == 'warn'


def test_invalid_mode_is_rejected(env):
    conn, ds = env
    _param_def(conn)
    with pytest.raises(RolloutError) as excinfo:
        switch_mode(ds, 'strict')
    assert excinfo.value.code == 'SUPPLIER_CATEGORY_GATE_MODE_INVALID'
    assert ds.query('SELECT id FROM control_parameter_values') == []


def test_missing_parameter_definition_is_rejected(env):
    _, ds = env
    with pytest.raises(RolloutError) as excinfo:
        switch_mode(ds, 'enforce')
    assert excinfo.value.code == 'SUPPLIER_CATEGORY_PARAM_MISSING'


def test_dry_run_writes_nothing(env):
    conn, ds = env
    _param_def(conn)
    result = switch_mode(ds, 'enforce', actor='carol', dry_run=True)
    assert result['changed'] is True and result['dry_run'] is True
    assert ds.query('SELECT id FROM control_parameter_values') == []
    assert ds.query('SELECT id FROM audit_logs') == []
    assert current_mode(ds) == 'warn'