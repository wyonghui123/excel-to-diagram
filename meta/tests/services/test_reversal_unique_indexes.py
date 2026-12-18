# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 调用 v505.migrate/verify(db_path) 且直连 sqlite3 + PRAGMA 校验索引（已登记 sqlite-only 文件）
# ALLOW_RAW_SQL: 唯一索引验收需在 tmp 库自建最小物理表并直接插行断言 IntegrityError。
"""红冲唯一约束（spec-reversal-exception-hardening-2026-12-11 §4 P0-1 / §6 #1）。

覆盖：
  · YAML 声明 → generate_create_index 产出 (tenant_id, reversal_of_*_id) 前导
    的 partial unique 索引；
  · v505 迁移 DDL 与生成器输出逐字一致；
  · 迁移删旧非唯一索引 idx_customer_invoice_reversal_of；
  · 第二条同源红冲 → IntegrityError；跨租户同值放行；
  · 存量重复 → 迁移 fail-loud（RuntimeError，列出表名与组）；
  · 迁移幂等（连跑两次终态一致）。

说明：receipt 是 deliveries 的只读视图（object_type: view），红冲原单列的
物理载体是 deliveries.reversal_of_id，故第二处索引落在 delivery.yaml。
"""

import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

from meta.core.models import registry  # noqa: E402
from meta.core.schema_generator import SchemaGenerator  # noqa: E402
from meta.migrations import (  # noqa: E402
    v505__reversal_unique_and_hu_exception_doc as v505,
)

pytestmark = pytest.mark.unit

SCHEMA_DIR = os.path.join(ROOT, 'meta', 'schemas')


@pytest.fixture(scope='module', autouse=True)
def _load_schema_registry():
    registry.reload(SCHEMA_DIR)


def _generated_indexes(object_id):
    generator = SchemaGenerator(dialect='sqlite')
    meta_object = registry.get(object_id)
    assert meta_object is not None, '%s 未注册' % object_id
    return generator.generate_create_index(meta_object)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('CREATE TABLE customer_invoices ('
                     'id INTEGER PRIMARY KEY, tenant_id INTEGER, '
                     'reversal_of_invoice_id INTEGER)')
        conn.execute('CREATE TABLE deliveries ('
                     'id INTEGER PRIMARY KEY, tenant_id INTEGER, '
                     'reversal_of_id INTEGER)')
        conn.execute('CREATE TABLE hu_exceptions ('
                     'id INTEGER PRIMARY KEY, error_code TEXT NOT NULL, '
                     'stage TEXT)')
        conn.commit()
    finally:
        conn.close()
    return db_path


def _index_map(db_path, table):
    """索引名 → unique 标记（PRAGMA index_list: (seq, name, unique, ...)）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1]: row[2] for row in conn.execute(
            'PRAGMA index_list(%s)' % table)}
    finally:
        conn.close()


def _index_columns(db_path, index_name):
    conn = sqlite3.connect(str(db_path))
    try:
        # PRAGMA index_info: (seqno, cid, name)
        return [row[2] for row in conn.execute(
            'PRAGMA index_info(%s)' % index_name)]
    finally:
        conn.close()


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


# ---------------------------------------------------------------- YAML → DDL

def test_yaml_index_ddl_matches_migration_constant():
    invoice_indexes = _generated_indexes('customer_invoice')
    assert v505.DDL_CUSTOMER_INVOICE in invoice_indexes
    assert '(tenant_id, reversal_of_invoice_id)' in v505.DDL_CUSTOMER_INVOICE
    assert v505.DDL_CUSTOMER_INVOICE.endswith(
        'WHERE reversal_of_invoice_id IS NOT NULL')

    delivery_indexes = _generated_indexes('delivery')
    assert v505.DDL_DELIVERY in delivery_indexes
    assert '(tenant_id, reversal_of_id)' in v505.DDL_DELIVERY
    assert v505.DDL_DELIVERY.endswith('WHERE reversal_of_id IS NOT NULL')


# ---------------------------------------------------------------- 迁移形态

def test_migrate_creates_unique_indexes_and_drops_old(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('CREATE INDEX idx_customer_invoice_reversal_of '
                     'ON customer_invoices(reversal_of_invoice_id)')
        conn.commit()
    finally:
        conn.close()

    assert v505.migrate(db_path) is True
    assert v505.verify(db_path) is True

    invoice_map = _index_map(db_path, 'customer_invoices')
    assert invoice_map.get('uq_customer_invoice_reversal_of') == 1
    assert 'idx_customer_invoice_reversal_of' not in invoice_map
    assert _index_columns(db_path, 'uq_customer_invoice_reversal_of') == [
        'tenant_id', 'reversal_of_invoice_id']

    assert _index_map(db_path, 'deliveries').get('uq_delivery_reversal_of') == 1
    assert _index_columns(db_path, 'uq_delivery_reversal_of') == [
        'tenant_id', 'reversal_of_id']

    assert {'doc_type', 'doc_id'} <= _columns(db_path, 'hu_exceptions')


# ---------------------------------------------------------------- 唯一性

def test_second_reversal_rejected_but_cross_tenant_allowed(tmp_path):
    db_path = _make_db(tmp_path)
    assert v505.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('INSERT INTO customer_invoices '
                     '(tenant_id, reversal_of_invoice_id) VALUES (1, 100)')
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO customer_invoices '
                         '(tenant_id, reversal_of_invoice_id) VALUES (1, 100)')
        conn.execute('INSERT INTO customer_invoices '
                     '(tenant_id, reversal_of_invoice_id) VALUES (2, 100)')

        conn.execute('INSERT INTO deliveries '
                     '(tenant_id, reversal_of_id) VALUES (1, 100)')
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO deliveries '
                         '(tenant_id, reversal_of_id) VALUES (1, 100)')
        conn.execute('INSERT INTO deliveries '
                     '(tenant_id, reversal_of_id) VALUES (2, 100)')
        conn.commit()
    finally:
        conn.close()


def test_duplicate_gate_fails_loud(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('INSERT INTO customer_invoices '
                     '(tenant_id, reversal_of_invoice_id) VALUES (1, 200)')
        conn.execute('INSERT INTO customer_invoices '
                     '(tenant_id, reversal_of_invoice_id) VALUES (1, 200)')
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(RuntimeError) as excinfo:
        v505.migrate(db_path)
    assert 'customer_invoices' in str(excinfo.value)
    # 闸门失败必须整体回滚：旧数据保留、新索引未建
    assert 'uq_customer_invoice_reversal_of' not in _index_map(
        db_path, 'customer_invoices')


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v505.migrate(db_path) is True
    assert v505.migrate(db_path) is True
    assert v505.verify(db_path) is True
    assert _index_map(db_path, 'customer_invoices').get(
        'uq_customer_invoice_reversal_of') == 1