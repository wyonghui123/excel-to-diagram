# -*- coding: utf-8 -*-
"""T6.1 外部编号校验的测试数据构造（非 test 文件，集中放 raw SQL）。

[P2] 后端无关：数据源由 test_db_support.make_ds 按当前测试后端创建
（sqlite → 临时库文件；pg → 每用例隔离 schema）；建表/播种按语句执行，
DDL 使用跨后端可翻译的 ``INTEGER PRIMARY KEY`` 写法（PG 适配器自动补自增触发器）。

conftest 的 raw-SQL 守卫只扫描 `test_*.py`；把建表/播种集中到这里，
测试文件里就不出现 INSERT/UPDATE/DELETE 字面量。
"""

import tempfile
from pathlib import Path

from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import (
    _AdapterCompatConnection,
    _split_statements,
)

SCHEMA = """
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT
);
CREATE TABLE _sequences (
    sequence_name TEXT NOT NULL,
    current_value INTEGER NOT NULL DEFAULT 0,
    UNIQUE (sequence_name)
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    scope_bo TEXT,
    level TEXT,
    number_sequence_id INTEGER
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT
);
"""

SEEDS = """
INSERT INTO number_sequences
    (code, name, pattern, date_field, start_value, on_exhaust)
VALUES ('PO', '采购订单', 'PO-{DATE:yyyymm}-{SEQ:4}', 'order_date', 10, 'error');
INSERT INTO number_sequences
    (code, name, pattern, date_field, start_value, on_exhaust)
VALUES ('SO', '销售订单', 'SO-{SEQ:3}', 'order_date', 1, 'extend');
INSERT INTO type_definitions (scope_bo, level, number_sequence_id)
VALUES ('purchase_order', 'header', 1);
INSERT INTO type_definitions (scope_bo, level, number_sequence_id)
VALUES ('sales_order', 'header', 2);
"""


class _DoublesDS:
    """适配器薄包装：对用例暴露 execute/query，并提供 ``.conn.close()`` 兼容口。"""

    def __init__(self, adapter):
        self._adapter = adapter
        self.conn = _AdapterCompatConnection(adapter)

    def execute(self, sql, params=None):
        return self._adapter.execute(sql, params)

    def query(self, sql, params=None):
        return self._adapter.query(sql, params)

    def __getattr__(self, name):
        return getattr(self._adapter, name)


def _new_ds():
    tmpdir = tempfile.mkdtemp(prefix='doc_number_')
    adapter = _tds.make_ds(Path(tmpdir), 'document_number.db')
    for statement in _split_statements(SCHEMA):
        adapter.execute(statement)
    return _DoublesDS(adapter)


def build_ds():
    ds = _new_ds()
    for statement in _split_statements(SEEDS):
        ds.execute(statement)
    return ds


def build_numbering_ds(sequences):
    """按 (code, name, pattern, date_field, start_value, on_exhaust, desc) 播种序列。"""
    ds = _new_ds()
    for row in sequences:
        ds.execute(
            "INSERT INTO number_sequences "
            "(code, name, pattern, date_field, start_value, on_exhaust, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'active')",
            (row[0], row[1], row[2], row[3], row[4], row[5]))
    return ds


def insert_order_no(ds, table, order_no, row_id=None):
    if row_id is None:
        ds.execute('INSERT INTO %s (order_no) VALUES (?)' % table, [order_no])
    else:
        ds.execute('INSERT INTO %s (id, order_no) VALUES (?, ?)' % table, [row_id, order_no])
