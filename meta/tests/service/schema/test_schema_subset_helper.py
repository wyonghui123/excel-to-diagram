# -*- coding: utf-8 -*-
"""[P1-4] schema_subset 自身的行为约束"""
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.tests.shared import schema_subset as ss


@pytest.fixture()
def conn():
    connection = sqlite3.connect(':memory:')
    yield connection
    connection.close()


def test_snapshot_is_parsed():
    tables = ss.available_tables()
    assert 'vendor_invoices' in tables
    assert 'purchase_contract_schedules' in tables
    assert len(tables) > 100


def test_table_ddl_unknown_table_raises():
    with pytest.raises(KeyError, match='no_such_table'):
        ss.table_ddl('no_such_table')


def test_create_tables_matches_snapshot_columns(conn):
    ss.create_tables(conn, ['vendor_invoices', 'vendor_invoice_lines'])
    invoice_cols = {row[1] for row in conn.execute('PRAGMA table_info(vendor_invoices)')}
    assert {'document_category', 'match_pricing_mode', 'settlement_mode'} <= invoice_cols
    assert 'contract_schedule_id' in {
        row[1] for row in conn.execute('PRAGMA table_info(vendor_invoice_lines)')}


def test_create_tables_reports_missing_tables(conn):
    with pytest.raises(KeyError, match='no_such_table'):
        ss.create_tables(conn, ['vendor_invoices', 'no_such_table'])


def test_create_tables_skips_unrequested_tables(conn):
    ss.create_tables(conn, ['purchase_contracts'])
    names = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert names - {'sqlite_sequence'} == {'purchase_contracts'}
