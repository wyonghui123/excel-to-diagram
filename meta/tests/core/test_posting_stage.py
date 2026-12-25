# -*- coding: utf-8 -*-
"""CAP-31 过账段编排内核测试（U-G2c）。

口径：事件键格式与历史逐字一致（历史红冲按段键定位）；内核只做
「生成键 → 过账 → 回查 txn → 挂转单边」的编排，不 commit、不吞跳过。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core import posting_stage
from meta.core.posting_stage import (
    StageResult,
    next_event_key,
    post_stage,
    post_transit,
)
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.transfer_order_service import (
    TransferOrderError,
    TransferOrderService,
)


class _DS:
    """按 SQL 特征分流的极简数据源（只覆盖内核用到的两条查询）。"""

    def __init__(self):
        self.events = {}

    def query(self, sql, params=None):
        params = list(params or [])
        if 'COUNT(DISTINCT source_event_key)' in sql:
            prefix = str(params[2])[:-1]  # 去掉 LIKE 末尾的 %
            keys = [key for key in self.events
                    if key.startswith(prefix) and not key.endswith(':in')]
            return [{'c': len(keys)}]
        if 'source_event_key = ?' in sql:
            rows = []
            for index, line_id in enumerate(self.events.get(params[0], [])):
                rows.append({'id': 1000 + index, 'source_line_id': line_id})
            return rows
        return []


@pytest.fixture
def posted(monkeypatch):
    """替身过账：记录事件键并把行号登记进假数据源。"""
    calls = {}

    def fake_post(self, entries, source):
        key = source['source_event_key']
        calls[key] = [entry['source_line_id'] for entry in entries]
        self.ds.events[key] = list(calls[key])
        return {'skipped': False, 'reason': None}

    monkeypatch.setattr(InventoryPostingService, 'post_entries', fake_post)
    return calls


def _patch_attach(monkeypatch, result=True):
    calls = []

    def fake_attach(ds, platform_ds, rule, line_id, txn_id, qty,
                    target_item=None, unit=None, derived_by=''):
        calls.append({'rule': rule, 'line_id': line_id, 'txn_id': txn_id,
                      'qty': qty, 'target_item': target_item, 'unit': unit,
                      'derived_by': derived_by})
        return result

    monkeypatch.setattr(posting_stage, 'attach_edge', fake_attach)
    return calls


def _entry(line_id, item_id=101, qty=5.0, uom='pcs'):
    return {'source_line_id': line_id, 'item_id': item_id, 'qty': qty,
            'uom_id': uom}


# ---------------- event_key 口径 ----------------

def test_event_key_matches_legacy_formats():
    """golden：顺序键 / 固定键 / 在途入键，与迁移前逐字一致。"""
    ds = _DS()
    assert next_event_key(
        ds, doc_type='transfer_order', doc_id=7, stage='ship',
        sequential=True) == 'transfer_order:7:ship:1'
    ds.events['transfer_order:7:ship:1'] = [11]
    assert next_event_key(
        ds, doc_type='transfer_order', doc_id=7, stage='ship',
        sequential=True) == 'transfer_order:7:ship:2'
    assert next_event_key(
        ds, doc_type='shipment', doc_id=7, stage='transit:ship'
    ) == 'shipment:7:transit:ship'


def test_event_key_ignores_in_suffix_when_counting():
    """在途入键 `:in` 不计入序号，避免第二次发货直接跳到 3。"""
    ds = _DS()
    ds.events['transfer_order:7:transit_ship:1'] = [11]
    ds.events['transfer_order:7:transit_ship:1:in'] = [11]
    assert next_event_key(
        ds, doc_type='transfer_order', doc_id=7, stage='transit_ship',
        sequential=True) == 'transfer_order:7:transit_ship:2'


# ---------------- post_stage ----------------

def test_post_stage_maps_txns_and_attaches_edges(monkeypatch, posted):
    ds = _DS()
    edges = _patch_attach(monkeypatch)
    result = post_stage(
        ds, doc_type='transfer_order', doc_id=7, stage='ship',
        entries=[_entry(11, item_id=101), _entry(12, item_id=102)],
        sequential=True, edge_rule='transfer_order_line_to_issue_txn',
        edge_target='item', derived_by='transfer_order_service')
    assert result == StageResult(txns={11: 1000, 12: 1001}, skipped=False,
                                 event_key='transfer_order:7:ship:1')
    assert posted['transfer_order:7:ship:1'] == [11, 12]
    assert [edge['target_item'] for edge in edges] == ['101', '102']
    assert [edge['txn_id'] for edge in edges] == [1000, 1001]
    assert edges[0]['derived_by'] == 'transfer_order_service'
    assert edges[0]['unit'] == 'pcs'


def test_post_stage_line_target_uses_line_id(monkeypatch, posted):
    ds = _DS()
    edges = _patch_attach(monkeypatch)
    post_stage(
        ds, doc_type='transfer_order', doc_id=7, stage='ship',
        entries=[_entry(11)], sequential=True,
        edge_rule='transfer_order_line_to_issue_txn')
    assert edges[0]['target_item'] == '11'


def test_post_stage_empty_entries_skips_posting(monkeypatch, posted):
    ds = _DS()
    result = post_stage(
        ds, doc_type='transfer_order', doc_id=7, stage='ship', entries=[],
        sequential=True)
    assert result.skipped is True
    assert result.txns == {}
    assert result.event_key == 'transfer_order:7:ship:1'
    assert posted == {}


def test_post_stage_edge_failure_policy(monkeypatch, posted):
    """warn 只告警不阻断；fail 显式抛出。"""
    ds = _DS()
    _patch_attach(monkeypatch, result=False)
    post_stage(ds, doc_type='transfer_order', doc_id=7, stage='ship',
               entries=[_entry(11)], sequential=True,
               edge_rule='transfer_order_line_to_issue_txn',
               on_edge_error='warn')
    with pytest.raises(RuntimeError):
        post_stage(ds, doc_type='transfer_order', doc_id=7, stage='ship',
                   entries=[_entry(11)], sequential=True,
                   edge_rule='transfer_order_line_to_issue_txn',
                   on_edge_error='fail')


# ---------------- post_transit ----------------

def test_post_transit_splits_out_and_in_keys(monkeypatch, posted):
    ds = _DS()
    edges = _patch_attach(monkeypatch)
    out_result, in_result = post_transit(
        ds, doc_type='transfer_order', doc_id=7, stage='transit_ship',
        out_entries=[_entry(11)], in_entries=[_entry(11)],
        sequential=True, in_suffix=':in',
        edge_rule='transfer_order_line_to_issue_txn')
    assert out_result.event_key == 'transfer_order:7:transit_ship:1'
    assert in_result.event_key == 'transfer_order:7:transit_ship:1:in'
    assert set(posted) == {
        'transfer_order:7:transit_ship:1',
        'transfer_order:7:transit_ship:1:in'}
    assert out_result.txns == {11: 1000}
    assert in_result.txns == {11: 1000}
    # 边只挂「出」侧
    assert [edge['txn_id'] for edge in edges] == [1000]


def test_post_transit_shipment_uses_underscore_in_suffix(posted):
    """发运在途键 `...:<leg>` / `...:<leg>_in`，且不再追加序号。"""
    ds = _DS()
    out_result, in_result = post_transit(
        ds, doc_type='shipment', doc_id=9, stage='transit:ship',
        out_entries=[_entry(21)], in_entries=[_entry(21)],
        in_suffix='_in')
    assert out_result.event_key == 'shipment:9:transit:ship'
    assert in_result.event_key == 'shipment:9:transit:ship_in'
    assert set(posted) == {'shipment:9:transit:ship',
                           'shipment:9:transit:ship_in'}


# ---------------- 在途配置缺失（服务侧注入口径） ----------------

def test_transit_ship_facts_requires_location(monkeypatch):
    from meta.core.delivery import lifecycle

    monkeypatch.setattr(
        lifecycle, 'delivery_facts',
        lambda ds, delivery_id: {'transit_mode': 'inventory'})
    with pytest.raises(TransferOrderError) as caught:
        TransferOrderService(None)._transit_ship_facts(5, {'from_org_id': 1})
    assert caught.value.rule == 'DLV_TRANSIT_CONFIG_INVALID'
    assert caught.value.field_name == 'transit_location_id'