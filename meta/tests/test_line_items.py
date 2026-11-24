# -*- coding: utf-8 -*-
"""[P2 2026-11-24] 行明细内核用例（spec-bo-generalization-p4 §15.4）。"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.line_items import LineItems, LineItemsError
from meta.core.meta_repository import MetaRepositoryError
from meta.tests import inventory_adjustment_doubles as adj
from meta.tests import inventory_test_doubles as inv

PARENT = 9001
OTHER_PARENT = 9002


@pytest.fixture()
def items():
    conn = adj.build_adjustment_db()
    yield LineItems(inv.MemDS(conn), 'inventory_adjustment')
    conn.close()


def _row(**overrides):
    data = {'item_id': inv.ITEM_ID, 'uom_id': inv.UOM_ID, 'qty': 1.0}
    data.update(overrides)
    return data


def test_declaration_resolved_from_yaml(items):
    assert items.table == 'inventory_adjustment_lines'
    assert items.parent_field == 'adjustment_id'
    assert items.sequence_field == 'line_no'
    assert items.line_object_id == 'inventory_adjustment_line'


def test_insert_fills_parent_and_sequence(items):
    ids = items.insert(PARENT, [_row(), _row(qty=2.0)])

    assert len(ids) == 2
    rows = items.load(PARENT)
    assert [row['adjustment_id'] for row in rows] == [PARENT, PARENT]
    assert [row['line_no'] for row in rows] == [1, 2]
    assert items.load(OTHER_PARENT) == []


def test_insert_keeps_explicit_sequence_and_continues_after_it(items):
    items.insert(PARENT, [_row(line_no=10)])
    items.insert(PARENT, [_row(qty=3.0)])

    rows = items.load(PARENT)
    assert [row['line_no'] for row in rows] == [10, 11]
    assert items.next_sequence(PARENT) == 12


def test_next_sequence_on_empty_parent_is_one(items):
    assert items.next_sequence(PARENT) == 1


def test_load_one_checks_parent(items):
    line_id = items.insert(PARENT, [_row()])[0]

    assert items.load_one(line_id, PARENT)['line_no'] == 1
    assert items.load_one(line_id, OTHER_PARENT) is None


def test_insert_rejects_undeclared_column(items):
    with pytest.raises(MetaRepositoryError) as excinfo:
        items.insert(PARENT, [_row(ghost_column='x')])
    assert excinfo.value.code == 'META_COLUMN_UNDECLARED'


def test_header_without_document_profile_is_rejected():
    with pytest.raises(LineItemsError) as excinfo:
        LineItems(inv.MemDS(adj.build_adjustment_db()), 'not_a_registered_bo')
    assert excinfo.value.code == 'LINE_HEADER_NOT_FOUND'
