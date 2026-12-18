"""波次模板服务测试（P2 · 快照建波次 + 单一事实审视 §11）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_wave_template_service.py
"""
import pytest

from meta.services.inventory_guard_service import InventoryError
from meta.services.wave_template_service import WaveTemplateService
from meta.tests.inventory_test_doubles import ITEM_ID, MemDS, ORG_ID
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import (
    WAVE_TEMPLATE_ID, add_wave_template, build_wave_allocation_db,
    set_wave_template_allocation_mode)


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _setup():
    conn = build_wave_allocation_db()
    create_tables(conn, ['wave_templates'])
    return conn, MemDS(conn)


def _wave_row(conn, wave_id):
    return conn.execute(
        'SELECT allocation_mode, is_prefer_full_hu, is_clear_location, '
        'min_remaining_shelf_life_days, wave_template_id, status '
        'FROM waves WHERE id = ?', [wave_id]).fetchone()


def test_create_wave_snapshots_template():
    """快照建波次：执行段参数从模板复制，draft 态，含模板溯源。"""
    conn, ds = _setup()
    add_wave_template(conn, allocation_mode='fifo', prefer_full_hu=True,
                      clear_location=True, min_shelf=30)
    result = WaveTemplateService(ds).create_wave_from_template(
        WAVE_TEMPLATE_ID, ORG_ID, wave_no='W-SNAP-1')
    row = _wave_row(conn, result['wave_id'])
    assert row[0] == 'fifo'          # allocation_mode 快照
    assert row[1] == 1               # is_prefer_full_hu 快照
    assert row[2] == 1               # is_clear_location 快照
    assert row[3] == 30              # min_remaining_shelf_life_days 快照
    assert row[4] == WAVE_TEMPLATE_ID  # 溯源弱引用
    assert row[5] == 'draft'


def test_inactive_template_rejected():
    """非 active 模板不可建波次。"""
    conn, ds = _setup()
    add_wave_template(conn, status='draft')
    with pytest.raises(InventoryError) as error:
        WaveTemplateService(ds).create_wave_from_template(WAVE_TEMPLATE_ID, ORG_ID)
    assert error.value.code == 'WAVE_TEMPLATE_NOT_ACTIVE'


def test_missing_template_rejected():
    """模板不存在拒绝。"""
    conn, ds = _setup()
    with pytest.raises(InventoryError) as error:
        WaveTemplateService(ds).create_wave_from_template(9999, ORG_ID)
    assert error.value.code == 'WAVE_TEMPLATE_NOT_FOUND'


def test_snapshot_isolated_from_template_edit():
    """快照隔离（§11 单一事实）：模板编辑不回溯已建波次。"""
    conn, ds = _setup()
    add_wave_template(conn, allocation_mode='fefo')
    result = WaveTemplateService(ds).create_wave_from_template(
        WAVE_TEMPLATE_ID, ORG_ID, wave_no='W-ISO-1')
    assert _wave_row(conn, result['wave_id'])[0] == 'fefo'

    set_wave_template_allocation_mode(conn, 'lifo')
    # 波次快照仍 fefo，不受模板后续编辑影响
    assert _wave_row(conn, result['wave_id'])[0] == 'fefo'


def test_create_wave_with_explicit_lines():
    """显式选单：selection_rule_json.lines 生成 wave_line。"""
    conn, ds = _setup()
    add_wave_template(conn, selection_rule={
        'lines': [
            {'demand_object_type': 'delivery_line', 'demand_object_id': 1,
             'demand_line_id': 1, 'item_id': ITEM_ID, 'qty_requested': 10.0},
            {'demand_object_type': 'delivery_line', 'demand_object_id': 2,
             'demand_line_id': 1, 'item_id': ITEM_ID, 'qty_requested': 5.0},
        ]
    })
    result = WaveTemplateService(ds).create_wave_from_template(
        WAVE_TEMPLATE_ID, ORG_ID, wave_no='W-LINES-1')
    assert result['created_lines'] == 2
    rows = conn.execute(
        'SELECT line_no, demand_object_type, demand_object_id, demand_line_id, '
        'item_id, qty_requested FROM wave_lines WHERE wave_id = ? '
        'ORDER BY line_no', [result['wave_id']]).fetchall()
    assert len(rows) == 2
    assert rows[0] == (1, 'delivery_line', 1, 1, ITEM_ID, 10.0)
    assert rows[1] == (2, 'delivery_line', 2, 1, ITEM_ID, 5.0)
